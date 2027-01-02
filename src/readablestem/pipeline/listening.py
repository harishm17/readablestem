"""A listening transcript: roughly what a blind student's screen reader says for a converted
document, worked out from the final HTML, so an instructor can hear it before sharing it.

Three blind reviewers asked for this. It is built on the server from the same HTML the student
gets, in reading order, with no model call:

- landmarks (main, navigation, footer, regions, in the plain words of `LISTEN_LABELS`, the
  string table the review screen shares), headings with their level ("Heading level 2:
  Kinematics"), paragraphs (a `<br>` is a pause), quotations (closed by "End quote"), lists
  ("List, 3 items", then each item), links ("link" before the text, as screen readers say it)
  and the page title. The title, the language, the skip link and the bare landmark that open the
  page are marked `Item.before` (by kind, never by words): Play starts after them;
- equations spoken by the speech rules the review screen uses (`pipeline.speech`): the
  stored reading of the equation when the job has one (the same string "Read aloud roughly
  as" shows, `speeches`), else a fresh reading of the MathML. Never LaTeX: a
  reading that looks like LaTeX is dropped (`speakable`, the rule the review screen applies too);
- figures (alt text, caption, long description), tables (caption, size, column headers, then
  every row with its headers), pictures kept as images read as
  "not converted", page breaks and language changes.

It is an approximation: NVDA, JAWS and VoiceOver each speak differently (the page says so).
Nothing is stored or logged. `web.listen` keeps the transcripts the app shows in memory; the
second look (`pipeline.second_look`) reads one to compare it with the page.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from html import escape
from html.parser import HTMLParser
from itertools import pairwise

from readablestem.core.types import Kind
from readablestem.pipeline import script_marks
from readablestem.pipeline.html_checks import read_plain, without_pictures

logger = logging.getLogger(__name__)

MAX_ITEMS = 6000  # a transcript stops here, with a last item saying so
ROWS_COUNTED = 8  # ... but the rows of a table past these do not count (a table has 300 at most)
MAX_DEPTH = 60  # nesting followed; a deeper tree is read flat

# What an unreadable equation is called, so the transcript never goes quiet about one.
NO_READING = "no spoken reading available"
BLANK = "blank"  # said for a table cell with nothing in it, as a screen reader says it
NO_DESCRIPTION = "no description"  # said for a picture with no alt text


def speakable(text: str | None) -> str:
    """A spoken reading to show, or "" when the text is not one. Speech is words ("v equals d
    over t"); a string with a backslash, braces, a caret or an underscore is LaTeX that stood
    in for a reading, and no screen may present that as what a person hears. The review
    screen's "Read aloud roughly as" and this transcript apply the same rule."""
    value = (text or "").strip()
    return "" if not value or re.search(r"[\\{}^_]", value) else value


@dataclass(frozen=True)
class Item:
    """One thing a screen reader would say, with its role.

    `ref` is the item's stable id: it comes from the element the item was made from (the
    element's own `id`, else its place among its parent's children), so it is the same on
    every load of the same result and unique in the page. The player keeps a reader's place
    by it, never by a count or a word.

    `say` is the words a voice speaks (a paragraph is just its text; a heading adds its
    level). `kinds` are what the item is, for "next heading" and "next equation": its own
    kind first ("heading", "equation", "paragraph", ...), then any others it holds (a paragraph
    with an equation inside also lists "equation")."""

    role: str
    text: str
    say: str
    kinds: tuple[str, ...]
    lang: str = ""
    ref: str = ""
    before: bool = False  # said before the lesson: title, skip link, the bare landmark
    anchor: str = ""  # the id of the student page's element at or just before this item
    thing: str = ""  # the equation, picture or table itself, as safe HTML for the side panel

    @property
    def kind(self) -> str:
        return self.kinds[0]


# --------------------------------------------------------------------------- a small tree

VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
SKIPPED = frozenset({"head", "style", "script", "template", "noscript", "title", "svg"})
INLINE = frozenset(
    {
        "a", "abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "del", "dfn", "em", "i",
        "img", "ins", "kbd", "label", "mark", "math", "q", "s", "samp", "small", "span", "strong",
        "sub", "sup", "time", "u", "var", "wbr",
    }
)  # fmt: skip
# End tags a start tag closes (a <li> opened while another is open).
_CLOSES = {
    "li": {"li"},
    "dt": {"dt", "dd"},
    "dd": {"dt", "dd"},
    "tr": {"tr", "td", "th"},
    "td": {"td", "th"},
    "th": {"td", "th"},
    "p": {"p"},
    "option": {"option"},
}


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)

    def get(self, name: str) -> str:
        return self.attrs.get(name, "")

    def has_class(self, name: str) -> bool:
        return name in self.get("class").split()


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.stack = [self.root]
        self.ids: dict[str, Node] = {}
        self.title = ""
        self.proves = False  # the document has a proof
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        closed = self._implied(tag)
        if closed:
            self._close_to(closed)
        node = Node(tag, {k: (v or "") for k, v in attrs})
        if node.get("id"):
            self.ids.setdefault(node.get("id"), node)
        self.stack[-1].children.append(node)
        if tag == "title":
            self._in_title = True
        if tag not in VOID and len(self.stack) < MAX_DEPTH + 40:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if self._open(tag):
            self._close_to(tag)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        self.stack[-1].children.append(data)

    def _open(self, tag: str) -> bool:
        return any(n.tag == tag for n in self.stack[1:])

    def _implied(self, tag: str) -> str | None:
        """The open tag a start tag ends (an <li> after an unclosed <li>), found through
        inline elements only: a <li> inside a nested list never ends the outer one."""
        wanted = _CLOSES.get(tag, set())
        for node in reversed(self.stack[1:]):
            if node.tag in wanted:
                return node.tag
            if node.tag not in INLINE:
                return None
        return None

    def _close_to(self, tag: str) -> None:
        while len(self.stack) > 1:
            node = self.stack.pop()
            if node.tag == tag:
                return


def parse(html: str) -> _Builder:
    """The page as a tree, the data of its pictures left out. A page that is not written as ours
    are (`read_plain`) is read by `HTMLParser`, from its start."""
    html = without_pictures(html)
    builder = _Builder()
    if not read_plain(html, (builder,)):
        builder = _Builder()
        builder.feed(html)
        builder.close()
    builder.proves = _PROVES.search(html) is not None
    return builder


# ----------------------------------------------------------------------------- the words

# What each kind of decision is called, for the review screen's headings and for the role a
# screen reader says in Listen (this module): one table, so the two never say it two ways.
KIND_LABELS = {
    Kind.EQUATION: "Equation",
    Kind.FIGURE: "Figure",
    Kind.TABLE: "Table",
    Kind.HEADING: "Heading",
    Kind.PARAGRAPH: "Paragraph",
    Kind.LIST_ITEM: "List item",
}

# The other roles Listen names, in plain words: not the ARIA terms ("Complementary
# landmark", "Content information landmark") a person who has never met them would not know.
LISTEN_LABELS = {
    "main": "Main content",
    "navigation": "Navigation",
    "complementary": "Side notes",
    "contentinfo": "Footer",
    "banner": "Header",
    "region": "Section",
    "search": "Search",
    "list": "List",
    "page-title": "Page title",
    "page-language": "Page language",
    "language-change": "Language change",
    "caption": "Caption",
    "image": "Image",
    "image-not-converted": "Image, not converted",
    "not-converted": "Not converted",
    "note": "Note",
    "footnote": "Footnote",
    "term": "Term",
    "definition": "Definition",
    "code": "Code",
    "quote": "Quote",
    "end-quote": "End quote",
    "page-break": "Page break",
    "section-closed": "Collapsed section",
    "expandable": "Expandable section",
    "row": "Row",
    "section": "Section",
    "long-description": "Long description",
    "skip-link": "Skip link",
}

_LANDMARKS = {
    "main": LISTEN_LABELS["main"],
    "nav": LISTEN_LABELS["navigation"],
    "aside": LISTEN_LABELS["complementary"],
    "footer": LISTEN_LABELS["contentinfo"],
    "header": LISTEN_LABELS["banner"],
}
_ROLE_LANDMARKS = {
    role: LISTEN_LABELS[role]
    for role in ("main", "navigation", "complementary", "contentinfo", "banner", "region", "search")
}
_EQUATION = KIND_LABELS[Kind.EQUATION]
_FIGURE = KIND_LABELS[Kind.FIGURE]
_TABLE = KIND_LABELS[Kind.TABLE]
_PARAGRAPH = KIND_LABELS[Kind.PARAGRAPH]
_LIST_ITEM = KIND_LABELS[Kind.LIST_ITEM]
_HEADING = KIND_LABELS[Kind.HEADING]
# The leading items that are not the lesson, by kind and never by the words they say.
_BEFORE_KINDS = frozenset({"title", "language", "skip-link"})
_SPACE = re.compile(r"\s+")


_BEFORE_PUNCT = re.compile(r" ([,;:!?.)])(?=[\s,;:!?)\]]|[\"'”\u2019](?!\w)|$)")  # (not " .'s")
NESTED_END = "End of nested list"
NESTED_ENDS = "End of {} nested lists"
BREAK = "\ue000"  # a <br> inside text: a pause, said as a comma unless punctuation is there
_BREAKS = re.compile(rf"(?:\s*{BREAK})+\s*")
# The start and end of a formula inside text: two with only a space between them stand apart on
# the page, and said without a pause they are one ("C sub V equals V c sub V n V equals N").
_MATH, _END_MATH = "\ue005", "\ue006"
_APART = re.compile(rf"{_END_MATH}\s+{_MATH}|\u2003")  # (an em space is a wide gap in a line)
_MATH_MARK = re.compile(f"[{_MATH}{_END_MATH}]")
# A box alone in a formula, after a paragraph's last sentence, is the sign that a proof is done
# (after a question, or a number alone, it is a box to fill in; after words with no formula in a
# document without a proof, or after the only words of a list item, one to tick).
_PROOF_OPENS = re.compile(r"\W*[Pp]roof\b")
_PROVES = re.compile(r"\b(?:Proof|Theorem|Lemma)\b")
_LAST_BOX = re.compile(rf"{_MATH}(?:filled )?square{_END_MATH}\s*$")
_SENTENCE_END = re.compile(rf"[.!][^\w{_MATH}]*$")
_PAUSE = re.compile(rf"([.,;:!?])?{BREAK}")


# Raised and lowered text (`<sup>`, `<sub>`) inside text: the start and end of each, kept in the
# text until `_words` has the whole of it, because whether "end superscript" is said depends on
# what follows ("cm3 and", "cm3." need none, "x2y" does). A page reads "cm3" and "H2O" as
# written; Listen says which digits are raised or lowered.
_SCRIPT_WORDS = {"\ue001": "superscript", "\ue003": "subscript"}
_SCRIPT_END = {"\ue002": "end superscript", "\ue004": "end subscript"}
_ORDINAL = re.compile(r"(\d)\ue001(st|nd|rd|th)\ue002")
_SCRIPT_MARK = re.compile("[\ue001-\ue004]")
_SCRIPT_ENDS_TEXT = re.compile(r"[\ue002\ue004](?=[\s.,;:!?)\]\ue001\ue003]|$)")
_SCRIPT_END_MARK = re.compile("[\ue002\ue004]")


# In code a space before a mark is the author's ("git add .", "S -> a . B"): the mark after it is
# kept from the rule for a sentence (`_BEFORE_PUNCT`) until the words are written (`_Builder.add`).
_KEPT = "\ue007"
_CODE_PUNCT = re.compile(r"(?:^|(?<=\s))(?=[,;:!?.)])")


def _proof_done(text: str, *, tick: bool, proves: bool, alone: bool = False) -> str:
    """A paragraph's words with the box that ends a proof said as that. `tick`: they stand where a
    statement to tick does. `proves`: the document has a proof. `alone`: a box with no words
    ends an open proof."""
    box = _LAST_BOX.search(text) if text.rstrip().endswith(_END_MATH) else None
    if box is None:
        return text
    if not text[: box.start()].strip():
        return "end of proof" if alone and not tick else text
    if len(text[: box.start()].split(maxsplit=2)) < 2:
        return text
    if _SENTENCE_END.search(text, max(0, box.start() - 20), box.start()) is None:
        return text
    argued = not tick and (proves or _MATH in text[: box.start()])
    if not argued and _PROOF_OPENS.match(text) is None:
        return text
    return f"{text[: box.start()]}end of proof"


def _script_words(text: str) -> str:
    """The words for the raised and lowered runs of `text`: none for the ending of an ordinal
    ("10th"), "superscript" or "subscript" before the run, and "end superscript" or "end
    subscript" after it when text goes on right behind it."""
    if "\ue001" not in text and "\ue003" not in text:
        return text
    text = _ORDINAL.sub(r"\1\2", text)
    text = _SCRIPT_ENDS_TEXT.sub("", text)
    text = _SCRIPT_END_MARK.sub(lambda m: f" {_SCRIPT_END[m.group(0)]} ", text)
    return _SCRIPT_MARK.sub(lambda m: f" {_SCRIPT_WORDS[m.group(0)]} ", text)


_FOOTNOTE_MARK = re.compile(r"(\d{1,3}|[*∗†‡§¶]+)[.)]?\s+")  # noqa: RUF001


def _links_back(node: Node) -> bool:
    return node.get("role") == "doc-backlink" or any(
        _links_back(child) for child in node.children if isinstance(child, Node)
    )


_LEFT_MARK = re.compile(r"^[.,;:](?:\s+|$)")


def spoken_words(text: str) -> str:
    # Superscript characters (a table cell's or a caption's "10⁸") are said as a <sup> is.
    text = script_marks.RAISED_RUN.sub(
        lambda m: f"\ue001{unicodedata.normalize('NFKC', m[0])}\ue002", text
    )
    text = _MATH_MARK.sub("", _APART.sub(BREAK, _script_words(text)))
    text = _BREAKS.sub(BREAK, _SPACE.sub(" ", text)).strip(f" {BREAK}")
    text = _PAUSE.sub(lambda m: f"{m.group(1) or ','} ", text)
    return _BEFORE_PUNCT.sub(r"\1", _SPACE.sub(" ", text).strip())


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


_ROMAN = (
    (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"),
    (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
)  # fmt: skip


def _ol_marker(kind: str, n: int) -> str:
    """What a browser draws before item `n` of an `<ol type=kind>` ("9", "c", "iv"); a number
    where the type has no form for it (zero, a negative, a roman numeral over 3999)."""
    if kind in ("a", "A") and n >= 1:
        letters = ""
        while n:
            n, r = divmod(n - 1, 26)
            letters = chr(97 + r) + letters
        return letters.upper() if kind == "A" else letters
    if kind in ("i", "I") and 1 <= n <= 3999:
        roman = ""
        for value, glyph in _ROMAN:
            while n >= value:
                roman, n = roman + glyph, n - value
        return roman.upper() if kind == "I" else roman
    return str(n)


def ol_markers(node: Node, entries: Sequence[Node]) -> list[str]:
    """The marker the browser draws before each item of a numbered list ("9.", "c.", "iv."),
    counted as HTML counts them: `start`, `reversed`, `type` and an item's own `value`. On the
    page that number is content (an exam's question 9), and it is nowhere in the item's words.
    A list that draws no markers has none to say: a bulleted list, and a list with
    `role="list"` (the output writes that role on every list with `list-style: none`: one
    whose printed markers are in its words, and an algorithm's steps)."""
    if node.tag != "ol" or node.get("role") == "list":
        return [""] * len(entries)

    def number(text: str, otherwise: int) -> int:
        return int(text) if re.fullmatch(r"\s*[+-]?\d+\s*", text) else otherwise

    backwards = "reversed" in node.attrs
    n = number(node.get("start"), len(entries) if backwards else 1)
    markers = []
    for entry in entries:
        n = number(entry.get("value"), n)
        markers.append(f"{_ol_marker(node.get('type'), n)}.")
        n += -1 if backwards else 1
    return markers


def _language_name(tag: str) -> str:
    from readablestem.pipeline.language import language_name

    return language_name(tag)


def _primary(tag: str) -> str:
    return tag.lower().replace("_", "-").split("-")[0]


def _xml(node: Node | str) -> str:
    """A MathML subtree as XML text, for `pipeline.speech` (annotations dropped: a
    TeX annotation is not a reading)."""
    if isinstance(node, str):
        return escape(node)
    if node.tag in ("annotation", "annotation-xml"):
        return ""
    attrs = "".join(
        f' {k}="{escape(v, quote=True)}"'
        for k, v in node.attrs.items()
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", k) and k not in ("id", "style", "class")
    )
    return f"<{node.tag}{attrs}>{''.join(_xml(c) for c in node.children)}</{node.tag}>"


class _Transcript:
    def __init__(
        self,
        builder: _Builder,
        speeches: Mapping[str, str] | None,
        picture_url: Callable[[str, str], str] | None = None,
        draw_math: Callable[[str], str] | None = None,
    ):
        self.ids = builder.ids
        self.proves = builder.proves
        self.speeches = speeches or {}
        self.picture_url = picture_url
        self.draw_math = draw_math
        self.items: list[Item] = []
        self._said: dict[str, str] = {}  # MathML -> its fresh reading, which nothing else decides
        self.lang = ""
        self.told = ""  # the language the listener takes the words to be in
        self.full = False
        self._label: str | None = None  # the role the next paragraph takes ("List item 2 of 5")
        self._marker = ""  # the number a numbered list draws before that item ("9.")
        self._marker_at = 0  # how many items there were when that list item began
        self._details = ""  # the role of text inside a <details> ("Long description")
        self._flagged = False  # inside a block kept as an image
        self._held: set[str] = set()  # kinds met inside the text being collected
        self._path: list[str] = []  # ids of the elements being read, innermost last
        self._children: dict[tuple[str, str], int] = {}  # elements of a tag met under a parent
        self._used: dict[str, int] = {}  # items made from an element so far
        self._taken: set[str] = set()  # item ids given out: each is unique in the page
        self._anchor = ""  # the last element with an id of its own met so far

    # ---------------------------------------------------------------- items

    def _key(self, tag: str, own: str = "") -> str:
        """The id of an element: its own `id`, else its tag and place among the elements of
        that tag under the same parent ("p1-e4/p3"). The same HTML gives the same ids."""
        if own:
            return own
        parent = self._path[-1] if self._path else ""
        seen = self._children[(parent, tag)] = self._children.get((parent, tag), 0) + 1
        return f"{parent}/{tag}{seen}" if parent else f"{tag}{seen}"

    def _ref(self, kind: str) -> str:
        """The next item's id: the element being read, then `~2`, `~3` for its further items
        (a table's rows, a list's entries)."""
        base = self._path[-1] if self._path else kind
        n = self._used.get(base, 0)
        while True:
            n += 1
            ref = base if n == 1 else f"{base}~{n}"
            if ref not in self._taken:
                break
        self._used[base] = n
        self._taken.add(ref)
        return ref

    def add(
        self, role: str, text: str, kind: str, *, say: str | None = None, held=(), thing: str = ""
    ) -> None:
        if self.full:
            return
        if self._left and self._lists:  # the outer list goes on: is this still the inner one?
            ended = NESTED_END if self._left == 1 else NESTED_ENDS.format(self._left)
            self._left = 0
            self.add(LISTEN_LABELS["list"], ended, "list", say=ended)
            if self._marker_at == len(self.items) - 1:
                self._marker_at += 1
        if len(self.items) >= self._most:
            self.full = True
            note = "The transcript stops here; the file goes on."
            role = LISTEN_LABELS["note"]
            ref = self._ref("note")
            self.items.append(
                Item(role, note, note, ("note",), self.lang, ref, anchor=self._anchor)
            )
            return
        text = spoken_words(text).replace(_KEPT, "")
        say = say.replace(_KEPT, "") if say is not None else None
        if say is None:
            say = f"{role}: {text}" if text else role
        kinds = (kind, *(k for k in dict.fromkeys(sorted(held)) if k != kind))
        self.items.append(
            Item(
                role,
                text,
                say,
                kinds,
                self.lang,
                self._ref(kind),
                anchor=self._anchor,
                thing=thing,
            )
        )

    def paragraph(self, text: str, kind: str = "paragraph", role: str = _PARAGRAPH) -> None:
        # (a mark that ends the formula printed above these words is not one of them)
        tick = self._lists and len(self.items) == self._marker_at  # an item's first words
        after = self._proving and "equation" in self.items[-1].kinds
        done = _proof_done(text, tick=bool(tick), proves=self.proves, alone=after)
        opens = _PROOF_OPENS.match(text) is not None
        self._proving = (self._proving or opens) and not done.endswith("end of proof")
        text = spoken_words(done)
        if not (self._algorithm and text == ";"):  # (";" alone is a step that does nothing)
            text = _LEFT_MARK.sub("", text)
        held = self._held
        self._held = set()
        if not text:
            return
        label, self._label = self._label, None
        if self._details:
            self.add(self._details, text, "figure", say=text, held=held)
        elif label:
            if self._marker and len(self.items) == self._marker_at:  # the item's first words
                text, self._marker = f"{self._marker} {text}", ""
            self.add(label, text, "list-item", say=text, held=held)
        else:
            self.add(role, text, kind, say=text, held=held)

    # ---------------------------------------------------------------- equations

    def math_speech(self, node: Node, element_id: str = "") -> str:
        """The reading of a <math> element: the job's stored reading, or a fresh one
        from the MathML; "" when none is words."""
        for key in (element_id, node.get("id")):
            said = speakable(self.speeches.get(key, "")) if key else ""
            if said:
                return said
        mathml = _xml(node)
        if mathml not in self._said:
            self._said[mathml] = self._fresh_reading(mathml)
        return self._said[mathml]

    @staticmethod
    def _fresh_reading(mathml: str) -> str:
        from readablestem.pipeline import speech

        try:
            return speakable(speech.mathml_to_speech(mathml))
        except Exception as exc:  # a reading aid: one bad equation never stops the page
            logger.warning("listen_speech_failed", extra={"exc_type": type(exc).__name__})
            return ""

    # ---------------------------------------------------------------- inline text

    def inline(self, node: Node | str, depth: int = 0) -> str:
        if isinstance(node, str):
            return re.sub(r"(?<=\s)(?=[,;:!?.)])", _KEPT, node) if self._algorithm else node
        if self._hidden(node) or node.tag in SKIPPED:
            return ""
        tag = node.tag
        if tag == "math":
            self._held.add("equation")
            return f" {_MATH}{self.math_speech(node) or NO_READING}{_END_MATH} "
        if tag == "br":
            return BREAK
        if tag == "img":
            return f" {self.image_words(node)} " if node.get("alt").strip() else ""
        if tag == "hr":
            return ""
        inner = self._children_text(node, depth)
        if tag == "code":
            return self._with_language(node, _CODE_PUNCT.sub(_KEPT, inner))
        # A raised link is a footnote's mark: "link 1" is its whole name, as before.
        marks_a_note = any(not isinstance(c, str) and c.tag == "a" for c in node.children)
        if tag in ("sup", "sub") and not marks_a_note:
            opening, closing = ("\ue001", "\ue002") if tag == "sup" else ("\ue003", "\ue004")
            return f"{opening}{inner}{closing}"
        if node.has_class("flagged-inline"):
            self._held.add("not-converted")
            return f" {spoken_words(inner)}, not converted "
        if tag == "a" and node.get("href"):
            self._held.add("link")
            name = spoken_words(inner) or spoken_words(node.get("aria-label")) or ""
            return f" link {name} " if name else " link "
        return self._with_language(node, inner)

    def _children_text(self, node: Node, depth: int) -> str:
        if depth > MAX_DEPTH:
            return ""
        return "".join(self.inline(c, depth + 1) for c in node.children)

    def _changes_language(self, node: Node) -> bool:
        """Is `node` in another language than the words around it? The program's own words
        ("answer blank", the contents list) are not said to be: they are English, as "List"
        and "graphic" are."""
        lang = node.get("lang")
        return (
            bool(lang)
            and _primary(lang) != _primary(self.told or lang)
            and not (node.has_class("readablestem") or node.has_class("toc"))
        )

    def _with_language(self, node: Node, text: str) -> str:
        if not spoken_words(text) or not self._changes_language(node):
            return text
        lang = node.get("lang")
        name, back = _language_name(lang), _language_name(self.told) if self.told else "the page"
        return (
            f" Language changes to {name}: {spoken_words(text)}. Language changes back to {back}. "
        )

    def image_words(self, node: Node) -> str:
        return f"graphic, {spoken_words(node.get('alt'))}"

    @staticmethod
    def _hidden(node: Node) -> bool:
        return (
            "hidden" in node.attrs
            or node.get("aria-hidden") == "true"
            or (node.get("role") in ("presentation", "none") and node.tag in ("img", "hr"))
        )

    def name_of(self, node: Node) -> str:
        label = spoken_words(node.get("aria-label"))
        if label:
            return label
        for ref in node.get("aria-labelledby").split():
            target = self.ids.get(ref)
            if target is not None:
                return spoken_words(self.inline(target))
        return ""

    # ---------------------------------------------------------------- blocks

    def walk(self, node: Node, depth: int = 0) -> None:
        """Say the children of `node` in order: runs of inline content become one item,
        each block says itself."""
        run: list[Node | str] = []

        def flush() -> None:
            if run:
                self._path.append(self._key("run"))
                try:
                    self.run(run)
                finally:
                    self._path.pop()
                run.clear()

        for child in node.children:
            if isinstance(child, str) or not self._stands(child):
                run.append(child)
                continue
            flush()
            if depth <= MAX_DEPTH:
                self.block(child, depth + 1)
        flush()

    def run(self, nodes: Sequence[Node | str]) -> None:
        """A run of inline content, said as one paragraph, except the page's own "skip to
        content" link: that is an item of its own (kind `skip-link`), said before the lesson.
        Both come from the run's element place, so the link's id is the one it always had."""
        part: list[Node | str] = []
        for node in nodes:
            if isinstance(node, Node) and node.tag == "a" and node.has_class("skip-link"):
                self.paragraph("".join(self.inline(c) for c in part))
                part = []
                self.skip_link(node)
            else:
                part.append(node)
        self.paragraph("".join(self.inline(c) for c in part))

    def skip_link(self, node: Node) -> None:
        self._held = set()
        name = spoken_words(self.inline(node)).removeprefix("link ")
        self._held = set()
        if name and not self._hidden(node):
            self.add(LISTEN_LABELS["skip-link"], name, "skip-link")

    @staticmethod
    def _block_like(node: Node) -> bool:
        """An inline element that holds blocks (a link around a figure, a span that wraps a
        paragraph) is walked as a block. Inline maths is not one, though its MathML children
        are not "inline" tags: in a list item or a cell it stays in the sentence it belongs to,
        and only display maths stands as its own equation."""
        if node.tag == "math":
            return node.get("display") == "block"
        return any(isinstance(c, Node) and c.tag not in INLINE for c in node.children)

    def block(self, node: Node, depth: int) -> None:
        if node.get("id"):
            self._anchor = node.get("id")
        self._path.append(self._key(node.tag, node.get("id")))
        try:
            self._block(node, depth)
        finally:
            self._path.pop()

    def _block(self, node: Node, depth: int) -> None:
        tag = node.tag
        if tag in SKIPPED or self._hidden(node) or self.full:
            return
        role = node.get("role")
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            return self.heading(node, int(tag[1]))
        if tag == "p":
            return self.p(node)
        if tag in ("ul", "ol"):
            return self.list(node, depth)
        if tag == "table" and role not in ("presentation", "none"):
            return self.table(node)
        if tag == "figure":
            return self.figure(node, depth)
        if tag == "details":
            return self.details(node, depth)
        if tag == "summary":
            return self.paragraph(self.inline(node), "expandable", LISTEN_LABELS["expandable"])
        if tag == "hr":
            if role == "doc-pagebreak" and node.get("aria-label"):
                self.add(LISTEN_LABELS["page-break"], node.get("aria-label"), "page-break")
            return
        if tag == "pre":
            return self.code(self._plain(node))
        if tag == "blockquote":
            self.add(LISTEN_LABELS["quote"], "", "quote")
            self.walk(node, depth)
            self.add(LISTEN_LABELS["end-quote"], "", "quote")
            return
        if tag == "dl":
            return self.definitions(node, depth)
        if tag == "img":
            return self.picture(node)
        if tag == "math":
            if node.get("display") == "block":
                return self.equation(node, "")
            self._held.add("equation")
            return self.paragraph(self.inline(node))
        if tag == "div" and node.has_class("equation"):
            return self.equation_block(node)
        if node.has_class("flagged"):
            return self.flagged(node, depth)
        if role == "doc-footnote":
            return self.footnote(node, depth)
        if role == "note" and tag != "p":
            with self.speaking(node):
                self.add(LISTEN_LABELS["note"], "", "note")
                return self.walk(node, depth)
        self.container(node)

    @contextmanager
    def speaking(self, node: Node) -> Generator[None]:
        """What is added inside is in the language of `node`, and a change to another one and
        back is said."""
        was, told, lang = self.lang, self.told, node.get("lang")
        changed = self._changes_language(node)
        self.lang = lang or was
        label = LISTEN_LABELS["language-change"]
        if changed:
            name = _language_name(lang)
            self.add(label, name, "language", say=f"Language changes to {name}")
            self.told = lang
        yield
        if changed:
            back = _language_name(told) if told else "the page language"
            self.add(label, back, "language", say=f"Language changes back to {back}")
        self.lang, self.told = was, told

    def container(self, node: Node) -> None:
        landmark = _ROLE_LANDMARKS.get(node.get("role")) or _LANDMARKS.get(node.tag)
        if (
            node.tag == "section"
            and not landmark
            and (node.get("aria-label") or node.get("aria-labelledby"))
        ):
            landmark = _ROLE_LANDMARKS["region"]
        # Only the page's own header and footer are landmarks, not those of a section.
        own = node.tag not in ("header", "footer") or node.get("role") or not self._sectioned
        landmark = landmark if own else None
        name = self.name_of(node) if landmark else ""
        if landmark:
            self.add(landmark, name, "landmark", say=f"{landmark}, {name}" if name else landmark)
        was_label, sectioned, algorithm = self._label, self._sectioned, self._algorithm
        self._algorithm = algorithm or node.has_class("algorithm")
        with self.speaking(node):
            self._label = None if node.tag in ("ul", "ol") else was_label
            self._sectioned = sectioned or node.tag in (
                "article", "section", "aside", "nav", "main",
            )  # fmt: skip
            self.walk(node, 0)
            self._sectioned = sectioned
            self._label = was_label
        self._algorithm = algorithm

    _sectioned = False
    _algorithm = False  # inside an algorithm's steps (`assemble.ALGORITHM_CLASS`)
    _most = MAX_ITEMS
    _lists = 0  # lists open around this point
    _left = 0  # lists inside a list that have just ended
    _proving = False  # a proof has begun that no box has ended

    def _plain(self, node: Node) -> str:
        """The words of a piece of code as they stand, its maths as it is spoken."""
        return "".join(
            c
            if isinstance(c, str)
            else f" {self.math_speech(c, c.get('id')) or NO_READING} "
            if c.tag == "math"
            else self._plain(c)
            for c in node.children
            if not isinstance(c, Node) or c.tag not in SKIPPED
        )

    def code(self, text: str) -> None:
        """A program is heard line by line, as a screen reader reads it: a comma said at a line's
        end is taken for one of the program's own. Where the indentation alone says what is
        inside what, the level is said where it changes (`_code_levels`)."""
        lines = [line for line in text.split("\n") if line.strip()]
        levels = _code_levels(lines)
        role, n = LISTEN_LABELS["code"], len(lines)
        self._most += max(0, n - 1)  # (one block of the file, however many lines)
        for i, line in enumerate(lines, 1):
            place = f"{role} line {i} of {n}" if n > 1 else role
            opening = f"{role}, {n} lines: " if n > 1 and i == 1 else f"{role}: " if i == 1 else ""
            words = spoken_words(_CODE_PUNCT.sub(_KEPT, line.strip()))
            if i > 1 and levels[i - 1] != levels[i - 2]:
                words = f"level {levels[i - 1]}: {words}"
            self.add(place, words, "code", say=f"{opening}{words}")

    def footnote(self, node: Node, depth: int) -> None:
        """A footnote says what it is and its mark ("Footnote 12: ..."), or the mark is heard as
        the first word of the note ("12 litres"). A number is its mark only where the note
        links back to it: "100 mL of water is used" starts with an amount."""
        with self.speaking(node):
            first = len(self.items)
            self.walk(node, depth)
        if first < len(self.items) and self.items[first].kind == "paragraph":
            item, role = self.items[first], LISTEN_LABELS["footnote"]
            mark = _FOOTNOTE_MARK.match(item.text)
            if mark and mark[1].isdigit() and not _links_back(node):
                mark = None
            text = item.text[mark.end() :] if mark else item.text
            role = f"{role} {mark[1]}" if mark else role
            self.items[first] = replace(item, role=role, text=text, say=f"{role}: {text}")

    def heading(self, node: Node, level: int) -> None:
        self._held = set()
        text = spoken_words(self.inline(node))
        held, self._held = self._held, set()
        if text:
            role = f"{_HEADING} level {level}"
            self.add(role, text, "heading", held=held)
            self._proving = _PROOF_OPENS.match(text) is not None

    def p(self, node: Node) -> None:
        role = node.get("role")
        text = self.inline(node)
        if role == "doc-endnote" or node.has_class("flag-note") or role == "note":
            held, self._held = self._held, set()
            if spoken_words(text):
                self.add(LISTEN_LABELS["note"], text, "note", held=held)
            return
        if node.has_class("original-text"):
            return self.paragraph(text, "not-converted", LISTEN_LABELS["not-converted"])
        if self._changes_language(node):
            name = _language_name(node.get("lang"))
            label = LISTEN_LABELS["language-change"]
            self.add(label, name, "language", say=f"Language changes to {name}")
        self.paragraph(text)

    def definitions(self, node: Node, depth: int) -> None:
        for child in node.children:
            if isinstance(child, Node) and child.tag in ("dt", "dd"):
                self._anchor = child.get("id") or self._anchor
                role = LISTEN_LABELS["term" if child.tag == "dt" else "definition"]
                blocks = next((i for i, c in enumerate(child.children) if self._stands(c)), None)
                words = Node(child.tag, child.attrs, child.children[:blocks])
                self.add(role, self.inline(words), "paragraph", held=self._take_held())
                if blocks is not None:  # (a second paragraph, a list, a table in the definition)
                    self.walk(Node(child.tag, child.attrs, child.children[blocks:]), depth + 1)
            elif isinstance(child, Node):
                self.block(child, depth + 1)

    def _stands(self, child: Node | str) -> bool:
        """Is it a block, not a part of the words around it?"""
        return isinstance(child, Node) and (child.tag not in INLINE or self._block_like(child))

    def _take_held(self) -> set[str]:
        held, self._held = self._held, set()
        return held

    # ---------------------------------------------------------------- lists

    def list(self, node: Node, depth: int) -> None:
        entries = [c for c in node.children if isinstance(c, Node) and c.tag == "li"]
        n = len(entries)
        count = _plural(n, "item")
        nested = ", nested" if self._lists else ""
        word = LISTEN_LABELS["list"]
        self.add(word, count + nested, "list", say=f"{word}, {count}{nested}")
        outer = self._label, self._marker, self._marker_at
        markers = ol_markers(node, entries)
        self._lists += 1
        for k, (entry, marker) in enumerate(zip(entries, markers, strict=True), 1):
            self._anchor = entry.get("id") or self._anchor
            label = self._label = f"{_LIST_ITEM} {k} of {n}"
            self._marker_at = len(self.items)
            self._marker = marker
            self.walk(entry, depth)
            if self._marker and not self.full and len(self.items) < self._most:
                # The item starts with something that is not words (an equation, a table, a
                # list of its own): its number is said by itself, before it.
                self.add(label, marker, "list-item", say=marker)
                self.items.insert(self._marker_at, self.items.pop())
            self._label, self._marker = None, ""
        self._lists -= 1
        self._left = self._left + 1 if self._lists else 0
        self._label, self._marker, self._marker_at = outer
        for child in node.children:  # stray content between items is read, not lost
            if isinstance(child, Node) and child.tag not in ("li",):
                self.block(child, depth + 1)

    # ---------------------------------------------------------------- equations

    def equation_block(self, node: Node) -> None:
        math = self._find(node, "math")
        label = ""
        for tag in self._iter(node):
            if tag.has_class("equation-label"):
                label = self._equation_label(tag)
        if math is None:
            return self.walk(node, 0)
        self.equation(math, node.get("id"), label)

    def drawn(self, math: Node) -> str:
        """The equation as MathML the browser draws, for the side panel, or "" when nobody asked
        for one. It is placed in an app page, so `draw_math` is the app's allowlist (`web.mathml`),
        as for every equation the review screens show; one it refuses is not drawn."""
        return self.draw_math(_xml(math)) if self.draw_math and math.tag == "math" else ""

    def equation(self, math: Node, element_id: str, label: str = "") -> None:
        text = self.math_speech(math, element_id) or NO_READING
        role = f"{_EQUATION} {label}" if label else _EQUATION
        self.add(role, text, "equation", say=f"{role}: {text}", thing=self.drawn(math))

    @staticmethod
    def _equation_label(node: Node) -> str:
        text = spoken_words("".join(_text_all(node)))
        text = re.sub(r"^Equation\s*", "", text)
        return text.strip("() ")

    def _find(self, node: Node, tag: str) -> Node | None:
        return next((n for n in self._iter(node) if n.tag == tag), None)

    def _iter(self, node: Node):
        for child in node.children:
            if isinstance(child, Node):
                yield child
                yield from self._iter(child)

    # ---------------------------------------------------------------- pictures

    def picture(self, node: Node, role: str = LISTEN_LABELS["image"]) -> None:
        alt = spoken_words(node.get("alt"))
        if self._flagged:
            return self.add(
                LISTEN_LABELS["image-not-converted"], alt or NO_DESCRIPTION, "not-converted",
                say=f"{LISTEN_LABELS['image-not-converted']}: {alt or NO_DESCRIPTION}",
            )  # fmt: skip
        if "alt" in node.attrs and not alt:
            return  # decorative: a screen reader skips it
        self.add(
            role, alt or NO_DESCRIPTION, "figure", say=f"{role}: {alt or NO_DESCRIPTION}",
            thing=self.thing_picture(node),
        )  # fmt: skip

    def thing_picture(self, node: Node) -> str:
        """The picture as an <img> with an address, never a copy: the page would carry every
        picture of the document before Play works. The address is that of the element the picture
        stands in (the innermost with an id, which its crop is stored under); with none, the panel
        says where the picture is. `loading="lazy"`: a narrow window does not draw the panel, and
        then the picture is not fetched."""
        kind = re.match(r"data:(image/[\w.+-]+)", node.get("src"))
        if kind is None:
            return ""
        owner = next((at for at in reversed(self._path) if at in self.ids), "")
        src = self.picture_url(owner, kind[1]) if owner and self.picture_url else ""
        if not src:
            return f"<p>{THING_ON_STUDENT_PAGE}</p>"
        alt = escape(node.get("alt"), quote=True)
        return f'<img src="{escape(src, quote=True)}" alt="{alt}" loading="lazy">'

    def figure(self, node: Node, depth: int) -> None:
        for child in node.children:
            if not isinstance(child, Node):
                continue
            if child.tag == "figcaption":
                self.paragraph(self.inline(child), "caption", LISTEN_LABELS["caption"])
            elif child.tag == "img":
                self.picture(child, _FIGURE)
            elif not self._hidden(child):
                self.block(child, depth + 1)

    def flagged(self, node: Node, depth: int) -> None:
        """A block kept as an image (an equation, a figure, a page, a table): what a screen
        reader gets is the picture's alt text, and the note that it was not converted."""
        was, self._flagged = self._flagged, True
        try:
            self.walk(node, depth)
        finally:
            self._flagged = was

    def details(self, node: Node, depth: int) -> None:
        summary = next(
            (c for c in node.children if isinstance(c, Node) and c.tag == "summary"), None
        )
        if node.has_class("toc-details"):
            # The contents list is navigation, not a section of the document: the landmark has
            # said "Navigation, Contents" and the student page draws the list open wherever the
            # browser can, so a listener hears the entries, not a control to open.
            for child in node.children:
                if child is not summary and isinstance(child, Node):
                    self.block(child, depth + 1)
            return
        label = spoken_words(self.inline(summary)) if summary is not None else ""
        self.add(LISTEN_LABELS["section-closed"], label, "expandable")
        was = self._details
        self._details = (
            LISTEN_LABELS["long-description"] if node.has_class("figure-description") else ""
        )
        for child in node.children:
            if isinstance(child, Node) and child.tag == "summary":
                continue
            if isinstance(child, str):
                self.paragraph(child)
            else:
                self.block(child, depth + 1)
        self._details = was

    # ---------------------------------------------------------------- tables

    def table(self, node: Node) -> None:
        grid = _grid(node)
        caption = ""
        for child in self._iter(node):
            if child.tag == "caption":
                caption = spoken_words(self.inline(child))
                break
        body = grid.body_rows()
        columns = grid.columns
        # The rows counted are the ones read out below ("Row 1 of 8"); the header row is said
        # as the column headers.
        size = f"{_plural(len(body) or len(grid.rows), 'row')}, {_plural(columns, 'column')}"
        heads = [h for c in range(columns) if (h := self.column_name(grid, c))]
        titles = (spoken_words(self.inline(c.node)) for c in grid.titles())
        said = ", ".join(dict.fromkeys(t for t in (caption, *titles, size) if t))
        if heads:
            said += ". Column headers: " + ", ".join(heads)
        self.add(
            _TABLE, said, "table", say=f"{_TABLE}, {said}", thing=_thing_table(node, self.drawn)
        )
        self._most += max(0, len(body) - ROWS_COUNTED)
        for number, r in enumerate(body, 1):
            row, words = f"{LISTEN_LABELS['row']} {number} of {len(body)}", self.row_words(grid, r)
            self.add(row, words, "table", say=f"{row}: {words}")

    def column_name(self, grid: _Grid, col: int) -> str:
        """The column's header cells, top to bottom, each said once; a title across the whole
        table is no name of a column (`table` says it)."""
        if col not in grid.names:
            titles = grid.titles()
            texts = (
                spoken_words(self.inline(h.node))
                for h in grid.column_header_cells(col)
                if h not in titles
            )
            grid.names[col] = " ".join(dict.fromkeys(t for t in texts if t))
        return grid.names[col]

    def columns_name(self, grid: _Grid, cell: _Cell) -> str:
        """The columns a body cell stands under: each of two, the first and the last of more,
        and none for a cell across the whole table (it heads the rows below it)."""
        columns = range(cell.col, cell.col + cell.cols)
        if cell.cols > 1 and cell.cols >= grid.columns:
            return ""
        names = list(dict.fromkeys(h for c in columns if (h := self.column_name(grid, c))))
        if len(names) < 2:
            return "".join(names)
        return f"{names[0]} {'and' if len(names) == 2 else 'to'} {names[-1]}"

    def row_words(self, grid: _Grid, r: int) -> str:
        """The cells of a row, each with the columns it stands under. An empty one is "blank"; where
        most of the row is empty, or all of it but the names it starts with, the blanks are
        counted after the rest, and a cell under no name says which column it stands in."""
        parts: list[tuple[str, bool, bool]] = []  # (words, a header's, a blank's) as printed
        rest: list[str] = []  # the filled ones, where the blanks are only counted
        for cell in grid.cells_over_row(r):
            words = spoken_words(self.inline(cell.node))
            if cell.row_header:
                parts += [(words, True, False)] if words else []
                rest += [words] if words else []
                continue
            names = self.columns_name(grid, cell)
            said = f"{names}: {words or BLANK}" if names else words or BLANK
            parts.append((said, False, not words))
            if words:
                rest.append(said if names else f"column {cell.col + 1}: {words}")
        blanks = sum(blank for _, _, blank in parts)
        # (a form: each name stands beside its own place to fill in)
        form = any(not a[1] and b[1] for a, b in pairwise(parts))
        nothing = blanks > 1 and all(header or blank for _, header, blank in parts)
        if form or not (nothing or 2 < blanks >= len(rest)):
            return "; ".join(words for words, _, _ in parts) or "empty row"
        return "; ".join([*rest, f"{'' if nothing else 'the other '}{blanks} {BLANK}"])


# ----------------------------------------------------------------- the thing itself (F-465)

MAX_THING_ROWS = 40  # table rows shown beside the transcript; the student page has them all
# What the panel says of a picture that has no address to load it from.
THING_ON_STUDENT_PAGE = "This picture is on the student page."
_THING_TAGS = frozenset(
    {"em", "strong", "i", "b", "sub", "sup", "code", "br", "span", "caption", "thead", "tbody",
     "tfoot", "tr", "th", "td", "table", "p"}
)  # fmt: skip
_THING_ATTRS = frozenset({"scope", "colspan", "rowspan"})


def _thing_html(node: Node | str, budget: list[int], drawn: Callable[[Node], str]) -> str:
    """A table's cells as safe HTML: text escaped, MathML kept, a short list of tags and
    attributes, everything else dropped to its text. `budget` counts the rows still allowed."""
    if isinstance(node, str):
        return escape(node)
    if node.tag in SKIPPED or "hidden" in node.attrs:
        return ""
    if node.tag == "math":
        return drawn(node)
    if node.tag == "tr":
        if budget[0] <= 0:
            return ""
        budget[0] -= 1
    inner = "".join(_thing_html(c, budget, drawn) for c in node.children)
    if node.tag not in _THING_TAGS:
        return inner
    if node.tag == "br":
        return "<br>"
    attrs = "".join(
        f' {k}="{escape(v, quote=True)}"'
        for k, v in node.attrs.items()
        if k in _THING_ATTRS and re.fullmatch(r"[A-Za-z0-9]{1,12}", v)
    )
    return f"<{node.tag}{attrs}>{inner}</{node.tag}>"


def _thing_table(node: Node, drawn: Callable[[Node], str]) -> str:
    return _thing_html(node, [MAX_THING_ROWS + 1], drawn)


def _text_all(node: Node | str) -> list[str]:
    if isinstance(node, str):
        return [node]
    return [t for c in node.children for t in _text_all(c)]


# -------------------------------------------------------------------------- table grids


@dataclass
class _Cell:
    node: Node
    row: int
    col: int
    rows: int
    cols: int
    header: bool
    in_head: bool
    scope: str

    @property
    def row_header(self) -> bool:
        return self.header and (
            self.scope in ("row", "rowgroup")
            or (not self.scope and not self.in_head and self.col == 0)
        )

    @property
    def column_header(self) -> bool:
        return self.header and not self.row_header


# A string of a line of code, or the comment that ends the line.
_STRING_OR_COMMENT = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|#.*""")


def _code_levels(lines: list[str]) -> list[int]:
    """How deep each line of a program stands (1 is the outermost), when the indentation is all
    that says it: each deeper line follows one that ends in ":" (Python), and it is no list of
    labels (assembly's `.L2:`). Else every line is 1: braces, or words such as `end`, are read out,
    and in other code (SQL, a listing) the indentation means nothing."""
    flat = [1] * len(lines)
    levels: list[int] = []
    stack: list[int] = []  # the indents open here
    opener = ""  # the line above, when it ends in ":"
    nests = False
    brackets = 0
    for line in lines:
        code = _STRING_OR_COMMENT.sub(r"\1", line.expandtabs()).rstrip()
        indent = len(line.expandtabs()) - len(line.expandtabs().lstrip())
        if not (brackets and levels):  # (a line inside open brackets goes on from the one above)
            if not stack or (indent > stack[-1] and opener):
                nests = nests or len(stack) > 1 or bool(re.match(r"\s*\w+ ", opener))
                stack.append(indent)
            elif indent > stack[-1]:
                return flat
            while len(stack) > 1 and indent < stack[-1]:
                stack.pop()
            if indent != stack[-1]:
                return flat
        levels.append(len(stack))
        bare = re.sub(r""""[^"]*"|'[^']*'""", "", code)
        brackets = max(0, brackets + sum((c in "([{") - (c in ")]}") for c in bare))
        opener = code if code.endswith(":") else ""
    return levels if nests else flat


class _Grid:
    def __init__(self) -> None:
        self.cells: list[_Cell] = []
        self.over: dict[int, list[_Cell]] = {}  # the cells of each row (`cells_over_row`)
        self.names: dict[int, str] = {}  # of the columns, once said (`_Transcript.column_name`)
        self.header_rows = 0
        self.rows: list[int] = []
        self.columns = 0

    def column_header_cells(self, col: int) -> list[_Cell]:
        return [
            c for c in self.cells
            if c.column_header and c.col <= col < c.col + c.cols and c.row < self.header_rows
        ]  # fmt: skip

    def titles(self) -> list[_Cell]:
        """The header cells that lie across the whole table."""
        across = (c for c in self.cells if c.column_header and c.row < self.header_rows)
        return [c for c in across if 1 < self.columns <= c.cols]

    def cells_in_row(self, r: int) -> list[_Cell]:
        return [c for c in self.cells_over_row(r) if c.row == r]

    def cells_over_row(self, r: int) -> list[_Cell]:
        """The cells of a row, those that reach down into it from a row above included."""
        return sorted(self.over.get(r, ()), key=lambda c: c.col)

    def body_rows(self) -> list[int]:
        return [r for r in self.rows if r >= self.header_rows]


def _grid(table: Node) -> _Grid:
    grid = _Grid()
    trs: list[tuple[Node, bool]] = []

    def collect(node: Node, in_head: bool) -> None:
        for child in node.children:
            if not isinstance(child, Node):
                continue
            if child.tag == "tr":
                trs.append((child, in_head))
            elif child.tag in ("thead", "tbody", "tfoot"):
                collect(child, child.tag == "thead")
            elif child.tag != "table":
                collect(child, in_head)

    collect(table, False)
    taken: set[tuple[int, int]] = set()
    for r, (tr, in_head) in enumerate(trs):
        grid.rows.append(r)
        c = 0
        for cell in tr.children:
            if not isinstance(cell, Node) or cell.tag not in ("td", "th"):
                continue
            while (r, c) in taken:
                c += 1
            rows = _span(cell.get("rowspan"))
            cols = _span(cell.get("colspan"))
            for dr in range(rows):
                for dc in range(cols):
                    taken.add((r + dr, c + dc))
            placed = _Cell(cell, r, c, rows, cols, cell.tag == "th", in_head, cell.get("scope"))
            grid.cells.append(placed)
            for over in range(r, r + rows):
                grid.over.setdefault(over, []).append(placed)
            c += cols
            grid.columns = max(grid.columns, c)
    heads = sum(1 for _, in_head in trs if in_head)
    if not heads:  # no <thead>: the leading rows made only of <th> are the column headers
        for r in grid.rows:
            row = grid.cells_in_row(r)
            if row and all(x.header and x.scope != "row" for x in row):
                heads += 1
            else:
                break
    grid.header_rows = heads
    for cell in grid.cells:
        if cell.header and cell.row < heads:
            cell.in_head = True
    return grid


def _span(value: str) -> int:
    try:
        return max(1, min(int(value), 60))
    except ValueError:
        return 1


# ------------------------------------------------------------------------------ the entry


def build_transcript(
    html: str,
    speeches: Mapping[str, str] | None = None,
    *,
    picture_url: Callable[[str, str], str] | None = None,
    draw_math: Callable[[str], str] | None = None,
) -> list[Item]:
    """The listening transcript of a converted document's HTML, in reading order.

    `speeches`: element id -> the stored spoken reading of an equation (the string the review
    screen shows as "Read aloud roughly as"), so the transcript says what the review screen
    says; an equation without one is read from its MathML.

    `picture_url`: element id and the media type of its picture in `html` -> the address that
    picture can be loaded from, or "" for none; the side panel loads it from there, and none is
    copied into the page. `draw_math`: an equation's MathML -> the MathML that panel may draw."""
    builder = parse(html)
    transcript = _Transcript(builder, speeches, picture_url, draw_math)
    root = _document(builder)
    lang = root.get("lang")
    transcript.lang = transcript.told = lang
    title = spoken_words(builder.title)
    if title:
        transcript.add(LISTEN_LABELS["page-title"], title, "title")
    if lang:
        transcript.add(
            LISTEN_LABELS["page-language"], _language_name(lang), "language",
            say=f"{LISTEN_LABELS['page-language']}: {_language_name(lang)}",
        )  # fmt: skip
    body = next((c for c in root.children if isinstance(c, Node) and c.tag == "body"), root)
    transcript.walk(body, 0)
    return _before_the_lesson(transcript.items)


def _document(builder: _Builder) -> Node:
    children = builder.root.children
    return next((c for c in children if isinstance(c, Node) and c.tag == "html"), builder.root)


def said_of(builder: _Builder, part: Node, speeches: Mapping[str, str] | None = None) -> list[Item]:
    """What is said for the children of `part`, a piece of the document `builder` parsed,
    with nothing of what comes before the lesson."""
    transcript = _Transcript(builder, speeches)
    transcript.lang = transcript.told = _document(builder).get("lang")
    transcript.walk(part, 0)
    return transcript.items


def _before_the_lesson(items: list[Item]) -> list[Item]:
    """Mark the leading items that are not the lesson: the title, the language, the skip link
    and the bare landmark that opens the content. Chosen by kind (and a landmark with no name
    of its own), never by what an item says; the first item after them is where Play starts."""
    end = 0
    for i, item in enumerate(items):
        if item.kind in _BEFORE_KINDS or (item.kind == "landmark" and not item.text):
            end = i + 1
        else:
            break
    return [replace(item, before=True) if i < end else item for i, item in enumerate(items)]

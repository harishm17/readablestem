"""Independent labels for outlined maths: what each formula of an OpenStax PDF holds.

OpenStax prints some books from MathJax, so a formula is drawn as filled glyph outlines and the PDF
has no characters for it. The same text is published as a web edition with every formula as MathML,
so the web MathML says what each outlined formula holds. The outline decode (step 3 of wave 14)
turns the outlines into characters; this module makes the labels the decode is measured against. It
is the label procedure of the plan ("The label procedure", section 4), in three parts:

(a) Extraction (`extract_formulas`): per `<math>` of a section's XHTML, its tokens (`mi`, `mn`,
    `mo`, `mtext` with `mathvariant`, in document order) and its structure tags, with the web
    page's artefacts normalised away.
(b) Alignment (`align`): the web formulas of a section, in document order, against the outlined
    elements of the PDF, in reading order, by dynamic programming over character-multiset
    similarity. One formula may match several elements (a line break split it) and one element
    several formulas (layout made them one picture). A pair under `MIN_SIMILARITY` is not made:
    the element is "unaligned".
(c) Comparison (`compare`): the multiset of the label's characters against the decode's, with
    `text_layer_compare`'s normalisation and, where the element gives class ids, the class fold;
    style as `mathvariant` against a known decoded style.

What the decode gives is read through one small format (`ElementChars`, `load_elements`): per
element its document, page, id, reading-order index, inline or display, and its characters in
order, each with its class id and style where decoded. Step 3's built decode and the $0 probe of
step 0b-7 each need only an adapter to that format; nothing here depends on either.

Private material: the web text and MathML of a CC BY-NC-SA book are never written into the
repository. This module only reads and computes; `scripts/outline_labels.py` writes under the cache.
"""

from __future__ import annotations

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from readablestem.core.mathchars import ACCENT_CHARS, OVER_ACCENT, base_char, char_variant
from readablestem.pipeline.text_layer_compare import symbol_bag

# A pair of a web formula and an element is made only at this character-multiset similarity or more.
MIN_SIMILARITY = 0.5
# One element may stand for up to this many consecutive formulas (layout makes a row of exercises
# one picture), and one formula for up to this many consecutive elements (a line break splits it).
MAX_MERGE = 6
# Formulas (by index) beyond the edge of a page's window that may still pair with its elements.
WINDOW_SLACK = 12
# Words beyond the first and last prose word of a page that its formulas may stand at.
PROSE_SLACK = 25
# A page belongs to a section when this many of its word 3-grams occur in the section's text, and
# at least this share of all its 3-grams do; or when at least this share of the section's own
# 3-grams are on the page (a table of key equations has few words, all on one page).
PAGE_MIN_HITS = 8
PAGE_MIN_SHARE = 0.2
SECTION_MIN_SHARE = 0.5
# Matched prose of a page more than this many words from the rest of its matches is a repeated
# phrase elsewhere in the section, not the page.
PAGE_GAP = 200
# A page the sections cover (this share of its prose 3-grams occur in them, the coverage
# `build_openstax.py` asks of a kept page) has a web formula for every formula it draws.
COVERED_SHARE = 0.8
# Prose words around a page's span still read as its words when the test of "outlined" looks for a
# formula's place.
WINDOW_PAD = 5


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


STRUCTURE_TAGS = frozenset(
    {
        "mfrac", "msqrt", "mroot", "msup", "msub", "msubsup", "mover", "munder", "munderover",
        "mmultiscripts", "mtable", "mtr", "mtd", "menclose", "mfenced", "mrow",
    }
)  # fmt: skip
_LEAF = frozenset({"mi", "mn", "mo", "mtext", "ms"})
# MathML a browser draws nothing for (or draws as something other than the content): the
# annotations of `semantics` (the web edition repeats every formula as content MathML), a phantom's
# contents, spacing.
_NOT_DRAWN = frozenset({"annotation", "annotation-xml", "mphantom", "mspace", "mglyph"})
# Characters with no glyph: invisible operators, zero-width and no-break spaces, joiners.
_INVISIBLE = dict.fromkeys(
    [*range(0x2061, 0x2065), 0x200B, 0x200C, 0x200D, 0xFEFF, 0x00A0, 0x2009, 0x200A, 0x2002, 0x2003]
)
# Two code points of one glyph. The web edition writes the minus sign U+2212, a text layer or a
# decode may give the hyphen; the check treats them as one sign, as `signs.py` does.
_SAME_GLYPH = dict.fromkeys("\u2212\u2010\u2011\u2012\u2013", "-")
RADICAL = "√"


@dataclass(frozen=True)
class Token:
    kind: (
        str  # mi, mn, mo, mtext, or "radical" (the sign msqrt and mroot draw and the markup omits)
    )
    text: str  # as the web writes it, styled code points turned into plain letters
    variant: str | None  # the mathvariant the web states (attribute, or a styled code point)


@dataclass(frozen=True)
class Formula:
    index: int  # document order within its section
    display: str  # "display" or "inline"
    tokens: tuple[Token, ...]
    tags: tuple[tuple[str, int], ...]  # structure tags and their counts

    def chars(self) -> list[tuple[str, str | None, str]]:
        """Every drawn character: (character, expected style, token kind), in document order."""
        out: list[tuple[str, str | None, str]] = []
        for token in self.tokens:
            letters = [c for c in token.text if not c.isspace()]
            for c in letters:
                out.append((c, _expected_style(token, c, len(letters)), token.kind))
        return out


def _expected_style(token: Token, char: str, length: int) -> str | None:
    """The mathvariant a letter is drawn in: as stated, else MathML's default for its token (a
    one-character `mi` is italic except an upper-case Greek letter; longer identifiers and
    text are upright). None for what has no letter style: digits, signs, punctuation."""
    if not char.isalpha():
        return None
    if token.variant:
        return "upright" if token.variant == "normal" else token.variant
    if token.kind == "mi" and length == 1:
        return "upright" if "GREEK CAPITAL" in unicodedata.name(char, "") else "italic"
    return "upright"


def _leaf_token(node: ET.Element) -> Token | None:
    kind = _local(node.tag)
    variant = node.get("mathvariant")
    out: list[str] = []
    for ch in "".join(node.itertext()):
        if ord(ch) in _INVISIBLE or ch in "⁡⁢⁣⁤":
            continue
        style = char_variant(ch)
        if style is not None:
            variant = variant or style
            ch = base_char(ch)
        out.append(ch)
    text = "".join(out).strip()
    if not text:
        return None  # an empty `mo` (and the like) draws nothing
    return Token("mtext" if kind == "ms" else kind, text, variant)


def _presentation(math: ET.Element) -> list[ET.Element]:
    """The presentation tree of a `<math>`: the first child of `semantics` (the web edition repeats
    the formula as content MathML after it), or the children."""
    for node in math:
        if _local(node.tag) == "semantics":
            kids = [k for k in node if _local(k.tag) not in {"annotation", "annotation-xml"}]
            return kids[:1]
    return list(math)


def _walk(node: ET.Element, tokens: list[Token], tags: Counter[str]) -> None:
    name = _local(node.tag)
    if name in _NOT_DRAWN:
        return
    if name in _LEAF:
        token = _leaf_token(node)
        if token is not None:
            tokens.append(token)
        return
    if name in STRUCTURE_TAGS:
        tags[name] += 1
    if name in {"msqrt", "mroot"}:
        tokens.append(Token("radical", RADICAL, None))
    kids = list(node)
    over = (
        kids[2]
        if name == "munderover" and len(kids) == 3
        else kids[1]
        if name == "mover" and len(kids) == 2
        else None
    )
    for child in kids:
        if child is over and node.get("accent") != "false" and _local(child.tag) == "mo":
            token = _leaf_token(child)
            if token is not None and token.text in OVER_ACCENT:
                tokens.append(Token("accent", token.text, None))
                continue
        _walk(child, tokens, tags)


def extract_formulas(xhtml: str) -> list[Formula]:
    """Label part (a): the formulas of one section's XHTML, in document order.

    Normalised, from the web edition's artefacts: only the presentation tree (not the content
    MathML it repeats), an empty `mo` and zero-width or no-break spaces dropped, invisible operators
    dropped, the contents of `mphantom` dropped (drawn as nothing), a styled code point turned into
    its letter and `mathvariant`, an accent such as the macron kept as a token, the radical sign
    added for `msqrt` and `mroot` (the page draws it; the markup has none), and the words of an
    `mtext` kept as text tokens (they count only where the PDF draws them as outlines)."""
    root = ET.fromstring(xhtml)
    formulas: list[Formula] = []
    for math in (e for e in root.iter() if _local(e.tag) == "math"):
        tokens: list[Token] = []
        tags: Counter[str] = Counter()
        for child in _presentation(math):
            _walk(child, tokens, tags)
        display = "display" if math.get("display") == "block" else "inline"
        tags.pop("mrow", None)  # grouping only
        formulas.append(Formula(len(formulas), display, tuple(tokens), tuple(sorted(tags.items()))))
    return formulas


# ------------------------------------------------------------------------ the elements' side


@dataclass(frozen=True)
class DecodedChar:
    c: (
        str | None
    )  # the decoded character; None: a refused mark (a drawn mark the decode did not name)
    cls: int | None = None  # class id, for a decoded outline; None for a typed character
    members: str = ""  # the other characters of the class the fold accepts for this one
    style: str | None = None  # decoded mathvariant, or None where unknown
    typed: bool = False  # a character of the PDF's own text layer inside the element's box


@dataclass(frozen=True)
class ElementChars:
    """The characters of one outlined element, as the decode gives them (the input format).

    JSON, per document: a list of `{"page", "id", "order", "display", "complete", "chars"}` with
    `page` counted from 0, `order` the reading-order index within the document, `display` "inline"
    or "display" ("block" is read as "display"), and `chars` a list of `{"c", "cls", "members",
    "style", "typed"}` (`c` null for a refused mark); optionally `place`, the top edge of the box
    as a share of the page's height (from 0 at the top), which breaks ties in the alignment."""

    document: str
    page: int
    id: str
    order: int
    display: str
    complete: bool
    chars: tuple[DecodedChar, ...]
    place: float | None = None  # the box's top edge as a share of the page's height, if known


def load_elements(path: Path) -> dict[str, list[ElementChars]]:
    """Read the `outlined-elements-1` format from a JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != "outlined-elements-1":
        raise ValueError("not an outlined-elements-1 file")
    out: dict[str, list[ElementChars]] = {}
    for doc, rows in data["documents"].items():
        elements = [
            ElementChars(
                document=doc,
                page=int(row["page"]),
                id=str(row["id"]),
                order=int(row["order"]),
                display="inline" if row["display"] == "inline" else "display",
                complete=bool(row.get("complete", True)),
                place=row.get("place"),
                chars=tuple(
                    DecodedChar(
                        c=ch.get("c"),
                        cls=ch.get("cls"),
                        members=ch.get("members") or "",
                        style=ch.get("style"),
                        typed=bool(ch.get("typed")),
                    )
                    for ch in row["chars"]
                ),
            )
            for row in rows
        ]
        out[doc] = sorted(elements, key=lambda e: e.order)
    return out


# ------------------------------------------------------------------------------ similarity


def _key(ch: str, accent: bool = False) -> str:
    """The character as the comparison reads it: NFKC, the code points of one glyph joined, and an
    accent (the over-script of a `mover`, or a mark the decode or a text layer gives for one) as the
    kind of accent it is, so the arrow of a vector, drawn over a letter, is the combining arrow."""
    if accent and ch in OVER_ACCENT:
        return f"<{OVER_ACCENT[ch]}>"
    if ch in ACCENT_CHARS:
        return f"<{ACCENT_CHARS[ch]}>"
    if ch == "\u23af":  # the horizontal line the decode names for a bar drawn over a letter
        return "<bar>"
    folded = unicodedata.normalize("NFKC", ch)
    return _SAME_GLYPH.get(folded, folded)


def _label_seq(formulas: Iterable[Formula]) -> list[str]:
    """The label's characters in document order, each as the comparison reads it (`_key`)."""
    return [_key(c, k == "accent") for f in formulas for c, _s, k in f.chars()]


def _element_seq(elements: Iterable[ElementChars]) -> list[str | None]:
    """The decode's characters in the order the elements give them, a refused mark as None."""
    return [None if d.c is None else d.c for e in elements for d in e.chars]


def _same(label: str, decoded: str | None) -> bool:
    """One label character against one decoded one: equal as the comparison reads them, a vector's
    arrow (drawn over its letter) the label's accent, a refused mark any character."""
    return decoded is None or label == _key(decoded) or label == _key(decoded, True)


def ordered_overlap(label: Sequence[str], decoded: Sequence[str | None]) -> tuple[int, int]:
    """(characters the two sequences share in order, characters they do not): the longest common
    subsequence of the label's characters and the decode's, a refused mark standing for any one
    character the label has, so `y = 1/3 x + 2` is nearer `y = 1/3 x + 2` than `y = 1/2 x - 3`,
    which the multiset of characters cannot say."""
    previous = [0] * (len(decoded) + 1)
    for ch in label:
        current = [0]
        for j, d in enumerate(decoded):
            if _same(ch, d):
                current.append(previous[j] + 1)
            else:
                current.append(max(previous[j + 1], current[j]))
        previous = current
    common = previous[-1]
    return common, len(label) + len(decoded) - 2 * common


# Weight of the page-position tie-break against a character of reward (rewards are multiples of
# a half, so it only decides between pairings whose rewards are equal).
POSITION_WEIGHT = 0.01


# ------------------------------------------------------------------------------- alignment


@dataclass(frozen=True)
class Pair:
    formulas: tuple[int, ...]  # formula indices (document order within the section)
    elements: tuple[int, ...]  # indices into the section's element list
    similarity: float


@dataclass
class Alignment:
    pairs: list[Pair] = field(default_factory=list)
    unaligned_formulas: list[int] = field(default_factory=list)  # in a page window, no pair
    unaligned_elements: list[int] = field(default_factory=list)


def align(
    formulas: Sequence[Formula],
    elements: Sequence[ElementChars],
    windows: Sequence[tuple[int, int]] | None = None,
) -> Alignment:
    """Label part (b): align one section's formulas to its elements.

    `elements` are in reading order, `formulas` in document order. `windows[j]` is the range of
    formula indices element j's page can hold (`page_windows`); without it every pair is eligible.
    A pair is one formula and one element, one formula and up to `MAX_MERGE` consecutive elements,
    or one element and up to `MAX_MERGE` consecutive formulas, made only at `MIN_SIMILARITY`. The
    set of non-crossing pairs with the highest total reward is found by dynamic programming; a
    pair's reward is the characters its two sides share, in order (`ordered_overlap`), less half of
    those they do not, so a merge that only adds characters of one side is worse than leaving that
    side unpaired. Between pairings of equal reward the one whose pairs lie nearest each other on
    the page wins: an element's place in its page's window (`ElementChars.place` down the window of
    formula indices) against the formula's index, `POSITION_WEIGHT` of a character at most."""
    n, m = len(formulas), len(elements)
    fseqs = [_label_seq([f]) for f in formulas]
    eseqs = [_element_seq([e]) for e in elements]
    fbags = [Counter(q) for q in fseqs]
    # Each decoded character under both readings `_same` accepts (as itself, as an accent), a
    # refused mark counted apart: the multiset bound on what a pair can share, cheap, before the
    # ordered one.
    ebags = [
        Counter(k for c in q if c is not None for k in {_key(c), _key(c, True)}) for q in eseqs
    ]
    erefused = [sum(1 for c in q if c is None) for q in eseqs]

    def eligible(i: int, j: int) -> bool:
        if windows is None:
            return True
        lo, hi = windows[j]
        return lo - WINDOW_SLACK <= i <= hi + WINDOW_SLACK

    def apart_from(i: int, j: int) -> float:
        """How far formula i is from where element j stands in its page's window, as a share of
        the window (0 when the element has no place or the window is empty)."""
        place = elements[j].place
        if windows is None or place is None:
            return 0.0
        lo, hi = windows[j]
        if hi < lo:
            return 0.0
        return min(1.0, abs(i - (lo + place * (hi - lo))) / (hi - lo + 1))

    cache: dict[tuple[tuple[int, ...], tuple[int, ...]], tuple[float, float]] = {}

    def score(fs: tuple[int, ...], es: tuple[int, ...]) -> tuple[float, float]:
        """(similarity, reward) of one pair; (0, 0) when a formula is out of a window."""
        got = cache.get((fs, es))
        if got is None:
            if not all(eligible(i, j) for i in fs for j in es):
                got = (0.0, 0.0)
            else:
                label = [c for i in fs for c in fseqs[i]]
                decoded = [c for j in es for c in eseqs[j]]
                lbag: Counter[str] = sum((fbags[i] for i in fs), Counter())
                dbag: Counter[str] = sum((ebags[j] for j in es), Counter())
                bound = min(
                    len(label),
                    len(decoded),
                    sum((lbag & dbag).values()) + sum(erefused[j] for j in es),
                )
                if 2 * bound < MIN_SIMILARITY * (len(label) + len(decoded)):
                    cache[(fs, es)] = (0.0, 0.0)  # it cannot reach `MIN_SIMILARITY` in order
                    return cache[(fs, es)]
                common, apart = ordered_overlap(label, decoded)
                total = 2 * common + apart
                gap = sum(apart_from(i, j) for i in fs for j in es) / (len(fs) * len(es))
                got = (
                    2 * common / total if total else 0.0,
                    common - 0.5 * apart - POSITION_WEIGHT * gap,
                )
            cache[(fs, es)] = got
        return got

    shapes = (
        [(1, 1)]
        + [(k, 1) for k in range(2, MAX_MERGE + 1)]
        + [(1, k) for k in range(2, MAX_MERGE + 1)]
    )
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step: list[list[tuple[int, int] | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(m + 1):
            if i == 0 and j == 0:
                continue
            top, how = -1.0, None
            if i > 0 and best[i - 1][j] > top:
                top, how = best[i - 1][j], (1, 0)  # a formula with no element
            if j > 0 and best[i][j - 1] > top:
                top, how = best[i][j - 1], (0, 1)  # an element with no formula
            for df, de in shapes:
                if i >= df and j >= de:
                    fs = tuple(range(i - df, i))
                    es = tuple(range(j - de, j))
                    similar, reward = score(fs, es)
                    if similar >= MIN_SIMILARITY and best[i - df][j - de] + reward > top:
                        top, how = best[i - df][j - de] + reward, (df, de)
            best[i][j] = top
            step[i][j] = how
    out = Alignment()
    i, j = n, m
    paired_f: set[int] = set()
    paired_e: set[int] = set()
    while i > 0 or j > 0:
        how = step[i][j]
        assert how is not None
        df, de = how
        if df and de:
            fs = tuple(range(i - df, i))
            es = tuple(range(j - de, j))
            out.pairs.append(Pair(fs, es, round(score(fs, es)[0], 4)))
            paired_f.update(fs)
            paired_e.update(es)
        i, j = i - df, j - de
    out.pairs.reverse()
    out.unaligned_elements = [j for j in range(m) if j not in paired_e]
    out.unaligned_formulas = [i for i in range(n) if i not in paired_f]
    return out


# ------------------------------------------------------------------- pages and sections


_WORD = re.compile(r"[a-z0-9]+")
_MATH = re.compile(r"<math\b.*?</math>", re.S | re.I)


def prose_stream(xhtml: str) -> tuple[list[str], list[int]]:
    """The section's prose words (head, style, script and MathML out, as
    `devset.words_outside_math`) and, for each formula in document order, how many prose words
    stand before it."""
    import html

    body = re.sub(r"<head\b.*?</head>", " ", xhtml, flags=re.S | re.I)
    body = re.sub(r"<(style|script)\b.*?</\1>", " ", body, flags=re.S | re.I)
    words: list[str] = []
    positions: list[int] = []
    pieces = _MATH.split(body)
    for k, piece in enumerate(pieces):
        text = html.unescape(re.sub(r"<[^>]+>", " ", piece)).lower()
        words.extend(_WORD.findall(text))
        if k < len(pieces) - 1:
            positions.append(len(words))
    return words, positions


def _grams(words: Sequence[str]) -> list[tuple[str, str, str]]:
    return [(words[i], words[i + 1], words[i + 2]) for i in range(len(words) - 2)]


@dataclass(frozen=True)
class PageSpan:
    section: str
    first_word: int  # the first and last prose word of the section the page's text matches
    last_word: int
    hits: int  # the page's word 3-grams that occur in the section
    coverage: float = 0.0  # the share of the page's 3-grams that occur in any section given


def _cluster(spots: list[int]) -> tuple[int, int]:
    """The densest run of positions with no gap over `PAGE_GAP` words: where the page really is,
    not a phrase it shares with another place in the section."""
    best: list[int] = []
    run: list[int] = []
    for p in spots:
        if run and p - run[-1] > PAGE_GAP:
            if len(run) > len(best):
                best = run
            run = []
        run.append(p)
    if len(run) > len(best):
        best = run
    return best[0], best[-1] + 2


def locate_pages(
    page_words: Sequence[Sequence[str]], sections: dict[str, Sequence[str]]
) -> dict[int, list[PageSpan]]:
    """Which sections each PDF page belongs to (by word 3-grams, as `build_openstax.py` matches
    pages to sections), and the stretch of each section's prose the page covers. A page may hold the
    end of one section and the start of the next (the key concepts and key equations of a
    chapter), so it gets every section that has at least `PAGE_MIN_HITS` of its 3-grams and
    `PAGE_MIN_SHARE` of the page's, best first. A page that matches none is absent. `page_words`
    are the pages' text-layer words, lower-case, `[a-z0-9]+`."""
    index: dict[str, dict[tuple[str, str, str], list[int]]] = {}
    for slug, words in sections.items():
        table: dict[tuple[str, str, str], list[int]] = {}
        for pos, g in enumerate(_grams(words)):
            table.setdefault(g, []).append(pos)
        index[slug] = table
    out: dict[int, list[PageSpan]] = {}
    for number, words in enumerate(page_words):
        grams = _grams(words)
        if len(grams) < 12:
            continue
        found: list[PageSpan] = []
        covered = sum(1 for g in grams if any(g in table for table in index.values())) / len(grams)
        for slug, table in index.items():
            hits = sum(1 for g in grams if g in table)
            mostly_here = hits >= SECTION_MIN_SHARE * len(table) and hits >= PAGE_MIN_HITS // 2
            if not mostly_here and (hits < PAGE_MIN_HITS or hits < PAGE_MIN_SHARE * len(grams)):
                continue
            spots = sorted(table[g][0] for g in grams if g in table and len(table[g]) == 1)
            if spots:
                first, last = _cluster(spots)
                found.append(PageSpan(slug, first, last, hits, covered))
        if found:
            out[number] = sorted(found, key=lambda s: -s.hits)
    return out


def section_order(spans: dict[int, list[PageSpan]], given: Sequence[str]) -> list[str]:
    """The sections some page belongs to, in the order `given` lists them (the web edition's order,
    which is the order of the book)."""
    used = {span.section for spans_of_page in spans.values() for span in spans_of_page}
    return [slug for slug in given if slug in used]


def page_windows(
    elements: Sequence[ElementChars],
    spans: dict[int, list[PageSpan]],
    positions: dict[str, Sequence[int]],
    order: Sequence[str],
) -> list[tuple[int, int]]:
    """For each element, the range of formula indices its page can hold, in the numbering of the
    formulas of `order`'s sections laid end to end (`positions[slug][i]` is how many prose words
    stand before formula i of that section): the formulas within `PROSE_SLACK` prose words of the
    page's matched text, in every section the page spans. An element on a page no section spans
    gets an empty window."""
    offset: dict[str, int] = {}
    total = 0
    for slug in order:
        offset[slug] = total
        total += len(positions[slug])
    out: list[tuple[int, int]] = []
    for e in elements:
        inside: list[int] = []
        for span in spans.get(e.page, []):
            if span.section not in offset:
                continue
            lo, hi = span.first_word - PROSE_SLACK, span.last_word + PROSE_SLACK
            inside += [
                offset[span.section] + i
                for i, p in enumerate(positions[span.section])
                if lo <= p <= hi
            ]
        out.append((min(inside), max(inside)) if inside else (1, 0))
    return out


# ------------------------------------------------------------------------------ comparison


@dataclass
class Comparison:
    label_only: list[str] = field(default_factory=list)  # label characters the decode lacks
    decode_only: list[str] = field(
        default_factory=list
    )  # decoded outline characters the label lacks
    typed_only: list[str] = field(
        default_factory=list
    )  # typed characters in the box the label lacks
    refused: int = 0  # refused marks in the elements (each absorbs one label-only character)
    absorbed: int = 0  # label-only characters a refused mark stands for
    folded: list[tuple[str, str]] = field(
        default_factory=list
    )  # (label, decoded) pairs the fold joined
    style: list[tuple[str, str, str]] = field(
        default_factory=list
    )  # (char, label style, decoded style)

    @property
    def same(self) -> bool:
        """The outlines' characters agree with the label's. A refused mark may stand for a label
        character the decode lacks; typed characters in the box that the label lacks (the prose a
        line's inline stretch holds between formulas) are `typed_only`, not a difference."""
        return not self.decode_only and len(self.label_only) <= self.refused


def _fold_candidates(d: DecodedChar) -> set[str]:
    if d.c is None:
        return set()
    found = {_key(d.c)} | {_key(m) for m in d.members}
    # A vector's arrow is drawn over its letter: the decode reads an arrow, the label an accent.
    found |= {_key(c, True) for c in [d.c, *d.members] if c in OVER_ACCENT}
    return found


def compare(formulas: Sequence[Formula], elements: Sequence[ElementChars]) -> Comparison:
    """Label part (c): the label's characters against the decode's, as multisets.

    Characters are compared as `text_layer_compare` does: NFKC, with the code points of one glyph
    (the minus sign and the hyphen) as one, and a letter's capital and small forms apart (the
    check's `compare_case`); no case folding here, so a Greek capital read for a Latin one shows.
    Where an element gives a class, a label character is the decoded one if it is any member of its
    class (the fold). Style: the label's `mathvariant` against a decoded style, where known."""
    label = [(_key(c, k == "accent"), s) for f in formulas for c, s, k in f.chars()]
    decoded = [d for e in elements for d in e.chars]
    result = Comparison(refused=sum(1 for d in decoded if d.c is None))
    # Exact matches first, then a maximum matching of the rest through the class fold.
    remaining_label: list[tuple[str, str | None]] = []
    open_decoded: list[DecodedChar] = []
    exact: Counter[str] = Counter(_key(d.c) for d in decoded if d.c is not None)
    used: Counter[str] = Counter()
    matched_style: list[tuple[str, str | None, DecodedChar]] = []
    by_char: dict[str, list[DecodedChar]] = {}
    for d in decoded:
        if d.c is not None:
            by_char.setdefault(_key(d.c), []).append(d)
    taken: dict[str, int] = {}
    for ch, st in label:
        if used[ch] < exact[ch]:
            d = by_char[ch][taken.get(ch, 0)]
            taken[ch] = taken.get(ch, 0) + 1
            used[ch] += 1
            matched_style.append((ch, st, d))
        else:
            remaining_label.append((ch, st))
    for ch, items in by_char.items():
        open_decoded.extend(items[taken.get(ch, 0) :])
    # Bipartite matching of what is left: a label character may be a member of a decoded class.
    options = [
        [k for k, d in enumerate(open_decoded) if ch in _fold_candidates(d)]
        for ch, _ in remaining_label
    ]
    owner: dict[int, int] = {}

    def augment(a: int, seen: set[int]) -> bool:
        for k in options[a]:
            if k in seen:
                continue
            seen.add(k)
            if k not in owner or augment(owner[k], seen):
                owner[k] = a
                return True
        return False

    for a in range(len(remaining_label)):
        augment(a, set())
    matched_label = set(owner.values())
    for k, a in owner.items():
        ch, st = remaining_label[a]
        d = open_decoded[k]
        result.folded.append((ch, d.c or ""))
        matched_style.append((ch, st, d))
    result.label_only = [ch for a, (ch, _s) in enumerate(remaining_label) if a not in matched_label]
    left = [d for k, d in enumerate(open_decoded) if k not in owner and d.c is not None]
    result.decode_only = [d.c for d in left if d.c is not None and not d.typed]
    result.typed_only = [d.c for d in left if d.c is not None and d.typed]
    result.absorbed = min(result.refused, len(result.label_only))
    for ch, st, d in matched_style:
        if st is None or d.style is None or not ch.isalpha():
            continue
        decoded_style = "upright" if d.style == "normal" else d.style
        if st != decoded_style:
            result.style.append((ch, st, decoded_style))
    return result


def symbol_difference(formulas: Sequence[Formula], elements: Sequence[ElementChars]) -> bool:
    """Whether the letters, digits and Greek letters differ as the equation step's symbol check sees
    them (`symbol_bag`: case-folded, accents out), the label against the decode with no fold."""
    label = "".join(c for f in formulas for c, _s, _k in f.chars())
    decoded = "".join(d.c for e in elements for d in e.chars if d.c is not None)
    return symbol_bag(label) != symbol_bag(decoded)


# ------------------------------------------------------- which formulas the PDF draws as outlines

TYPED_SHARE = 0.7  # of a formula's letters and digits the text layer must hold, at its place


def _alnum(formula: Formula) -> Counter[str]:
    return Counter(c.lower() for c, _style, _kind in formula.chars() if c.isalnum())


def drawn_as_outlines(
    page_words: Sequence[Sequence[str]],
    spans: dict[int, list[PageSpan]],
    stream: dict[str, Sequence[str]],
    positions: dict[str, Sequence[int]],
    formulas: dict[str, Sequence[Formula]],
) -> dict[tuple[str, int], tuple[int, bool]]:
    """The test of "drawn as outlines" that needs no decode, only the PDF's text layer and the web
    edition: a formula the PDF types has its letters and digits in the text layer, between the two
    prose words it stands between; one the PDF draws as outlines leaves a gap there.

    For each page and each section it holds, the page's words are matched to the section's prose
    words (`difflib`); a formula's place is the run of page words between the matched prose words
    on each side of it (`positions`), and the formulas that share a run take its characters in
    document order. A formula is typed when at least `TYPED_SHARE` of its letters and digits are
    found in what remains of the run. A formula with no letter or digit (a bare sign) is not
    judged. Returns `{(section, index): (page, typed)}`; a formula on two pages gets the first."""
    import difflib

    out: dict[tuple[str, int], tuple[int, bool]] = {}
    for page, found in sorted(spans.items()):
        if found[0].coverage < COVERED_SHARE:
            continue
        for span in found:
            words = stream[span.section]
            lo = max(span.first_word - WINDOW_PAD, 0)
            hi = min(span.last_word + WINDOW_PAD, len(words))
            matcher = difflib.SequenceMatcher(None, words[lo:hi], page_words[page], autojunk=False)
            at = {a + t: b + t for a, b, n in matcher.get_matching_blocks() for t in range(n)}
            matched = sorted(at)
            runs: dict[tuple[int, int], list[int]] = {}
            for index, position in enumerate(positions[span.section]):
                if not lo <= position <= hi:
                    continue
                here = position - lo
                before = max((k for k in matched if k < here), default=None)
                after = min((k for k in matched if k >= here), default=None)
                start = at[before] if before is not None else -1
                end = at[after] if after is not None else len(page_words[page])
                runs.setdefault((start, end), []).append(index)
            for (start, end), indices in runs.items():
                free = Counter("".join(page_words[page][start + 1 : end]))
                for index in indices:
                    need = _alnum(formulas[span.section][index])
                    total = sum(need.values())
                    if not total:
                        continue
                    held = {c: min(n, free[c]) for c, n in need.items()}
                    typed = sum(held.values()) >= TYPED_SHARE * total
                    if typed:
                        free.subtract(held)
                    out.setdefault((span.section, index), (page, typed))
    return out

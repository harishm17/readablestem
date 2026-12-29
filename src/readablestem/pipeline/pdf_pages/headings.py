"""The number a heading starts with (`section_number`, `heading_number`), the levels of a
document's headings (`heading_levels`), the evidence codes a heading or a contents entry
carries, and the links from the entries of a contents list to the headings they name
(`_contents_links`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from readablestem.core.types import Element, Kind, Link
from readablestem.pipeline import outline, slides

MAX_HEADING_CHARS = 200

HEADING_LEVEL_TOLERANCE = 0.05  # heading sizes within 5 % of each other share a level

# The PDF's own tags call this line a heading, "tagged heading h2" (`pipeline.tagged`).
REASON_TAGGED = "tagged heading h"

# A heading read from an image of a page (ADR 0007): the level the page reader gave it.
REASON_IMAGE_HEADING = "image heading h"

# Evidence codes on heading elements (`Element.reasons`). Content-free; heading_step reads
# them to decide confidence and review status.
REASON_LARGER_FONT = "larger font"

REASON_NUMBERED = "numbered section"

# The word "Abstract" alone on a line, bold or centered: the heading of the abstract.
REASON_ABSTRACT = "abstract label"

# A capital letter alone on a line in the sequence of an index or a glossary:
# a heading one level under the section it is in (`heading_levels`).
REASON_LETTER = "letter heading"

# "A. Reinforcement Learning" set in bold or italic on a line of its own (IEEE's subsections):
# one level under the section it is in, like a letter of an index.
REASON_LETTERED = "lettered title"

# "2.3 Speed", "Chapter 2: Motion", "IV. Results", "A) Units". Letters and roman numerals
# need a separator or a prefix ("A ball rolls" is not numbered).
SECTION_NUMBER = re.compile(
    r"^(?P<prefix>(?:Chapter|CHAPTER|Section|SECTION|Unit|UNIT|Part|PART|Lecture|LECTURE"
    r"|Module|MODULE|Appendix|APPENDIX)\s+)?"
    r"(?P<num>\d{1,3}(?:\.\d{1,3}){0,4}|[IVX]{1,5}|[A-Z])(?P<sep>[.:)]?)(?:\s+|$)"
)


def section_number(text: str) -> tuple[int, bool] | None:
    """(depth, list_like) when `text` starts with a section number, else None.

    "2.3 Speed" -> (2, False); "Chapter 2" -> (1, False); "1. Measure" -> (1, True)
    because "1." also starts list items; "A) Units" -> (1, True).
    """
    match = SECTION_NUMBER.match(text.strip())
    if not match:
        return None
    num, sep, prefix = match["num"], match["sep"], match["prefix"]
    if num[0].isdigit():
        depth = num.count(".") + 1
        return depth, depth == 1 and sep in (".", ")") and not prefix
    if not prefix and not sep:
        return None
    return 1, len(num) == 1 and num not in "IVX" and not prefix


# `Element.reasons` of a table of contents' entry (a list item): the link step looks for
# the heading it names (`_contents_links`).
CONTENTS_ENTRY = "contents entry"

# A bold body-size label that repeats ("Solution" under every example): bold text, not a
# heading (`heading_step.heading_fixes`).
REASON_RUN_IN_LABEL = "run-in label"


def tagged_level(element: Element) -> int | None:
    """The heading level the PDF's tags gave this element, else the level of its bookmark
    (`outline.REASON_OUTLINE`), else the level the page reader gave a heading read from an
    image of a page (`REASON_IMAGE_HEADING`), or None. A tag wins over a bookmark."""
    for prefix in (REASON_TAGGED, outline.REASON_OUTLINE, REASON_IMAGE_HEADING):
        for reason in element.reasons:
            if reason.startswith(prefix) and reason[len(prefix) :].isdigit():
                return int(reason[len(prefix) :])
    return None


def page_read_level(element: Element) -> int | None:
    """The level the page reader gave this heading, when nothing in the PDF gives one."""
    stated = (REASON_TAGGED, outline.REASON_OUTLINE)
    if any(reason.startswith(stated) for reason in element.reasons):
        return None
    return tagged_level(element)


def heading_levels(elements: Sequence[Element]) -> dict[str, int]:
    """Raw outline level (1-6) per heading element id, before outline repair.

    Sizes of size-based headings are clustered (within `HEADING_LEVEL_TOLERANCE`), the
    largest cluster is level 1. Bold body-size and plain numbered headings sit one level
    below the smallest size cluster; among them, deeper section numbers ("2.3.1" under
    "2.3") go one level deeper per extra number. A heading the PDF's tags gave a level
    (`REASON_TAGGED`) has that level. Used by heading_step and for the title.
    """
    headings = [e for e in elements if e.kind == Kind.HEADING]
    # Sizes are judged per slide deck (`slides.DECK_REASON`; every heading of a file with no
    # deck is in the one group None): a deck's title is level 1 and the rest of its headings
    # are under it, whatever sizes another deck uses.
    group_of = {e.id: slides.deck_number(e.reasons) for e in headings}
    level_of: dict[tuple[int | None, float], int] = {}
    below: dict[int | None, int] = {}
    titled_decks: set[int | None] = set()
    # In a deck each page's largest heading is its slide's title, and every slide title is one
    # level whatever its size: a slide may set its title in 80 points and the next in 48.
    slide_title: dict[str, int] = {}
    for group in set(group_of.values()):
        in_group = [e for e in headings if group_of[e.id] == group]
        titled = any(slides.DECK_TITLE_REASON in e.reasons for e in in_group)
        if titled:
            titled_decks.add(group)
        sized_in = [
            e
            for e in in_group
            if REASON_LARGER_FONT in e.reasons and slides.DECK_TITLE_REASON not in e.reasons
        ]
        if group is not None:
            # Two headings of the page's largest size ("Pros" and "Cons", alike within the
            # tolerance that makes one level of two sizes) are both titles: peers stay one level.
            largest: dict[int, float] = {}
            for e in sized_in:
                largest[e.page] = max(largest.get(e.page, 0.0), round(e.font_size or 0.0, 1))
            slide_title.update(
                (e.id, int(titled) + 1)
                for e in sized_in
                if round(e.font_size or 0.0, 1)
                >= largest[e.page] * (1 - HEADING_LEVEL_TOLERANCE) - 0.05
            )
            sized_in = [e for e in sized_in if e.id not in slide_title]
        sized = sorted({round(e.font_size or 0.0, 1) for e in sized_in}, reverse=True)
        # the deck's title is level 1: the rest start at 2, under the slide titles when there are
        level, top = int(titled) + int(any(group_of[k] == group for k in slide_title)), None
        for size in sized:
            if top is None or size < top * (1 - HEADING_LEVEL_TOLERANCE) - 0.05:
                level, top = level + 1, size
            level_of[group, size] = level
        below[group] = level + 1
    depth = {e.id: _section_depth(e) for e in headings if REASON_LARGER_FONT not in e.reasons}
    shallowest = min((d for d in depth.values() if d), default=1)
    levels: dict[str, int] = {}
    for e in headings:
        group = group_of[e.id]
        if slides.DECK_TITLE_REASON in e.reasons:
            raw = 1
        elif e.id in slide_title:
            raw = slide_title[e.id]
        elif REASON_LARGER_FONT in e.reasons:
            raw = level_of[group, round(e.font_size or 0.0, 1)]
        elif REASON_ABSTRACT in e.reasons:
            raw = min(2, below[group])  # one level under the title, when there is one
        else:
            raw = below[group] + max(0, (depth[e.id] or shallowest) - shallowest)
        level = tagged_level(e)
        if (
            level
            and group in titled_decks
            and any(r.startswith(REASON_IMAGE_HEADING) for r in e.reasons)
        ):
            # The page reader numbers a slide's headings from its own title (1); under the
            # deck's title that title is a slide title, as a typed slide's is.
            level += 1
        levels[e.id] = max(1, min(6, level or outline.weak_level(e) or raw))
    section = None  # the level of the last heading that is not a letter of an index
    for e in sorted(headings, key=lambda e: e.order):
        if REASON_LETTER not in e.reasons and REASON_LETTERED not in e.reasons:
            section = levels[e.id]
        elif section is not None:
            levels[e.id] = min(6, section + 1)  # one level under the section it heads
    return levels


def _section_depth(element: Element) -> int | None:
    """Depth of a real section number ("2.3.1" -> 3); list-style "1." does not count."""
    number = section_number(element.text or "")
    return number[0] if number and not number[1] else None


def _title_key(text: str) -> str:
    """A title for matching a contents entry with its heading: letters and digits of the
    words, case-folded, without the section number in front ("1.1 Drop times")."""
    words = re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFKC", text).casefold()).split()
    while (
        words and re.fullmatch(r"[\d.]+|[ivxlc]+|chapter|section|part", words[0]) and len(words) > 1
    ):
        words.pop(0)
    return " ".join(words)


_NUMBER_TAIL = re.compile(r" (\d{1,4}|[ivx]{1,6})$")

# The number a heading or a contents entry starts with, after its label if it has one:
# "3.2 Title", "Section 3.2: Title", "Chapter 4", "Appendix A", "B.2 Title", "Part IV", "II. Title".
# A letter is a number only after "Appendix" or with a number after it ("B.2"); a roman numeral
# only after a label or with the point that follows it ("II.").
_HEADING_NUMBER = re.compile(
    r"\s*(?:(?P<label>chapter|section|sec\.|\u00a7|part|appendix)\s*)?"
    r"(?P<num>\d+(?:\.\d+)*|[a-z](?:\.\d+)*|[ivxlc]+)\.?(?=\s|$|[:\u2013\u2014])",
    re.IGNORECASE,
)

_DIGITS = re.compile(r"\d+(?:\.\d+)*")

_LETTER = re.compile(r"[a-z]\.\d+(?:\.\d+)*")


def heading_number(text: str) -> tuple[str, str] | None:
    """The label ("chapter", "section", "part", "appendix" or "") and the number (lower case:
    "3.2", "a.1", "iv") that `text` starts with, or None. The one reading of "the number in
    front" for a heading and for the contents entry that names it (`_contents_links`) and for
    the references that name it (`text_pass`)."""
    shown = unicodedata.normalize("NFKC", text).lstrip()
    match = _HEADING_NUMBER.match(shown)
    if match is None:
        return None
    label = (match.group("label") or "").lower()
    label = "section" if label in ("sec.", "\u00a7") else label
    num = match.group("num").lower()
    if _DIGITS.fullmatch(num) or _LETTER.fullmatch(num):
        return label, num
    if len(num) == 1 and num.isalpha() and label == "appendix":
        return label, num
    if label and re.fullmatch(r"[ivxlc]+", num):
        return label, num
    if re.fullmatch(r"[ivx]+", num) and shown[len(num) : len(num) + 1] == ".":
        return label, num
    return None


def _roman(number: str) -> bool:
    """`number` (as `heading_number` gives it) is written in roman numerals."""
    return re.fullmatch(r"[ivxlc]+", number) is not None


def _contents_links(elements: list[Element]) -> list[Element]:
    """Each entry of a table of contents links to the heading it names, when the PDF's own
    links do not already say so (`text_pass` keeps those): a heading later in the document
    whose title is the entry's, once the section number is left out of both. When the entry and
    the heading both print a number ("2.1", "Appendix A"), it must be the same one: "3.1 The
    model" is not "2.1 The model", and of two headings with one title the number picks one.
    A section number and an outline's roman numeral are not compared ("4.1 Scope" in the
    contents of a file whose headings are "I. Scope", "II. ..."): there the title decides.
    An entry that names no heading, or more than one, is plain text."""
    headings: dict[str, list[Element]] = {}
    for e in elements:
        if e.kind == Kind.HEADING and e.text:
            headings.setdefault(_title_key(e.text), []).append(e)
    out = []
    for e in elements:
        if CONTENTS_ENTRY in e.reasons and e.text and not e.links:
            # An entry keeps its page number as its last word (a run of its own, kind "page").
            number = next((r for r in e.runs if r.kind == "page"), None)
            title = e.text[: number.start] if number else e.text
            key = _title_key(title)
            candidates = headings.get(key) or headings.get(_NUMBER_TAIL.sub("", key), [])
            printed = heading_number(title)
            found = [
                h
                for h in candidates
                if h.order > e.order
                and (
                    printed is None
                    or not (there := heading_number(h.text or ""))
                    or there[1] == printed[1]
                    or _roman(there[1]) != _roman(printed[1])
                )
            ]
            if len(found) == 1:
                link = Link(start=0, end=len(e.text), kind="internal", target_id=found[0].id)
                e = e.model_copy(update={"links": [link]})
        out.append(e)
    return out

"""What runs over a page break, written as one element.

The page reader reads one page at a time, so a paragraph that goes on over a page break comes back
in two parts; this step puts them together once the pages are read. The joined element stands on
the page it starts on, with that page's id and box, and `Element.last_page` says where it ends; an
inline equation of the later part keeps its own id and page.

Two parts are joined only when every one of these holds; anything unclear leaves both as they are:

- **Both pages say so** in the reader's report (`continues_to_next`, `continues_from_previous`). A
  page the image-page pass read, or that stays a picture, says nothing.
- **They meet at the break.** The later part is the first text on its page. The first part is the
  last of its page's running text. A footnote written as a paragraph may stand under the sentence
  that does go on: where the last block starts with a mark or a number and another of that run
  could go on too, or where the block right before it could, which one goes on is not known. A
  figure or a table may stand between them: they float to the top or the foot of a page. No
  heading or display equation does.
- **They are one text.** Two paragraphs, or a list item and the rest of it. The reader writes the
  rest as an item too, as every item gets a marker, so the page is asked: its line where the later
  part starts prints no marker (`_marked`). One with a printed label, a level deeper or in another
  language is an item of its own. Both are made the same way (`medium`, `role`), and their words go
  on (`joins.text_goes_on`).
- **Nobody has to look at either part.** A decision shows the picture of the page its element
  stands on, and that picture takes the place of the words when the reading is refused: a part with
  a required decision stays on its page. So does a later part with a doubt or a note that the first
  part does not have.

A table is never joined: its later part stays on its page and is marked as the rest of the one
before (`REASON_CONTINUED`, `_table_goes_on`), and is written under that one's header rows
(`assemble_tables.carry_headers`).

"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import takewhile

from readablestem.core import inline, triage
from readablestem.core.types import Element, Fix, Kind, LaterPart
from readablestem.pipeline import image_page
from readablestem.pipeline.assemble_tables import rebuilt_grid, repeats_header
from readablestem.pipeline.page_reader_build import OMITTED_WORDS_REASON, PageReport
from readablestem.pipeline.page_reader_layer_check import cited_lines
from readablestem.pipeline.pdf_pages.line_joins import text_goes_on
from readablestem.pipeline.pdf_pages.shared import REASON_CONTINUED

REASON_JOINED_PAGES = "joined across pages"

_TEXT = (Kind.PARAGRAPH, Kind.LIST_ITEM)
_FLOATS = (Kind.FIGURE, Kind.TABLE)
LineBreak = Callable[[str, str], tuple[str, str]]
# The numbered lines the reader was given of a page, as text; None for a page that has none.
Lines = Callable[[int], Sequence[str] | None]

# What a line starts with when it starts an item of a list: a bullet (any sign on its own but an
# opening bracket or quote, or the letter o set as one), or a number, a letter or a roman numeral
# with a full stop or a bracket after it.
_MARKER = re.compile(
    r"\s*⟨?\s*(?:[^\w\s(\[{\"'“‘«]|o(?=\s)|\(?(?:\d{1,3}|[A-Za-z]|[ivxlcIVXLC]{1,5})[.)])(?:[\s⟩]|$)"  # noqa: RUF001
)


@dataclass
class Joined:
    """The document with its parts joined. `into`: the id of each part that was joined onto
    another element, and that element's."""

    elements: list[Element]
    fixes: dict[str, Fix]
    into: dict[str, str] = field(default_factory=dict)


def join(
    elements: Sequence[Element],
    fixes: Mapping[str, Fix],
    *,
    built: Mapping[int, image_page.Built],
    lines: Lines,
    line_break: LineBreak,
    kept: Collection[int],
) -> Joined:
    """`elements` in reading order, with what goes on over a page break joined, and a table that
    goes on over one marked. `built`: the pages that were read; `kept`: the pages that stay a
    picture."""
    out = Joined(list(elements), dict(fixes))
    pages = {e.page for e in elements}
    # The last break first: a paragraph over three pages is then joined from its end, and the
    # part that is the whole of the middle page already holds the rest.
    for page in sorted(pages, reverse=True):
        if page + 1 not in pages or page in kept or page + 1 in kept:
            continue
        found = _parts(out, page, built, lines)
        if found is not None:
            _merge(out, *found, line_break)
        elif (part := _table_goes_on(out, page, built)) is not None:
            marked = part.model_copy(update={"reasons": [*part.reasons, REASON_CONTINUED]})
            out.elements[out.elements.index(part)] = marked
    if out.into:
        out.elements = [e.model_copy(update={"order": i}) for i, e in enumerate(out.elements)]
    return out


def _parts(
    out: Joined, page: int, built: Mapping[int, image_page.Built], lines: Lines
) -> tuple[Element, Element] | None:
    """The two parts of what runs over the break after `page`, or None."""
    if page not in built or page + 1 not in built:
        return None
    if not (_says_so(built[page], to_next=True) and _says_so(built[page + 1], to_next=False)):
        return None
    before, after = (_blocks(out, n, built) for n in (page, page + 1))
    head = next((e for e in after if e.kind not in _FLOATS), None)
    run = takewhile(lambda e: e.kind in (*_TEXT, *_FLOATS), reversed(before))
    text = [e for e in run if e.kind in _TEXT]
    if head is None or not text:
        return None
    tail = text[0]
    others = text[1:2] if (tail.text or "")[:1].isalpha() else text[1:]  # (a footnote's mark?)
    if any(text_goes_on(e.text or "", head.text or "") for e in others):
        return None
    if head.kind is Kind.LIST_ITEM:  # the rest of one, or one of its own?
        if tail.kind is not Kind.LIST_ITEM or head.id in built[page + 1].labelled:
            return None
        if (head.list_level or 1) > (tail.list_level or 1) or _marked(head, lines) is not False:
            return None
    # (a scan has no lines to ask: there the reports of both pages and the words say it)
    elif head.kind is not Kind.PARAGRAPH or (tail.kind is Kind.LIST_ITEM and _marked(head, lines)):
        return None
    alike = (tail.medium, tail.role, tail.preformatted) == (head.medium, head.role, False)
    if head.lang != tail.lang:
        return None
    if not alike or head.term_end is not None or tail.last_page not in (None, page):
        return None
    if any(
        f is not None and triage.tier_for(f) == "required"
        for f in map(out.fixes.get, (tail.id, head.id))
    ):
        return None
    if head.doubts or _notes(head, out.fixes) - _notes(tail, out.fixes):
        return None
    return (tail, head) if text_goes_on(tail.text or "", head.text or "") else None


def _says_so(page: image_page.Built, *, to_next: bool) -> bool:
    """Does the reader's report of the page say that it goes on (on the next page, or from the one
    before)?"""
    report = page.reader_report
    if not isinstance(report, PageReport):
        return False
    return report.continues_to_next if to_next else report.continues_from_previous


def _blocks(out: Joined, page: int, built: Mapping[int, image_page.Built]) -> list[Element]:
    """The blocks of the page's content: not its footnotes, nor the picture of it."""
    return [
        e
        for e in out.elements
        if e.page == page
        and e.display != "inline"
        and not image_page.is_original(e)
        and (page not in built or e.id not in built[page].footnotes)
    ]


def _table_goes_on(out: Joined, page: int, built: Mapping[int, image_page.Built]) -> Element | None:
    """The table that opens the next page, when it is the rest of the one that ends this page:
    both reports say the page goes on, nothing stands between the two, their columns are as many,
    and the later one has no header row of its own or the same one again. One with a caption is the
    rest only when that starts as the first one's does ("Table 2") or with "continued"."""
    if page not in built or page + 1 not in built:
        return None
    if not (_says_so(built[page], to_next=True) and _says_so(built[page + 1], to_next=False)):
        return None
    before, after = _blocks(out, page, built), _blocks(out, page + 1, built)
    if not before or not after or {before[-1].kind, after[0].kind} != {Kind.TABLE}:
        return None
    first, rest = (rebuilt_grid(out.fixes.get(e.id)) for e in (before[-1], after[0]))
    if first is None or rest is None or first.cols != rest.cols:
        return None
    if rest.header_rows and not (first.header_rows and repeats_header(first, rest)):
        return None
    label, again = (
        [w.strip(".:()").casefold() for w in (grid.caption or element.caption or "").split()[:2]]
        for grid, element in ((first, before[-1]), (rest, after[0]))
    )
    return after[0] if not again or again == label or again[0].startswith("cont") else None


def _notes(element: Element, fixes: Mapping[str, Fix]) -> set[str]:
    """What a person is told about the element: its failed checks, by code, and where its page's
    own text has other words (each such note is about words of its own)."""
    fix = fixes.get(element.id)
    notes = {OMITTED_WORDS_REASON} & set(element.reasons)
    notes |= {n.text for n in element.notes if n.kind == "layer"}
    if fix is not None:
        notes |= {c.code or c.name for c in fix.checks if not c.passed}
    return notes


def _marked(head: Element, lines: Lines) -> bool | None:
    """Does the page print a list marker where the element starts? None on a page with no lines
    to ask; yes for an element that names none of the page's lines (nothing says it has none)."""
    printed = lines(head.page)
    if printed is None:
        return None
    first = min(cited_lines(head.source_hint), default=0)
    return not 1 <= first <= len(printed) or _MARKER.match(printed[first - 1]) is not None


def _merge(out: Joined, tail: Element, head: Element, line_break: LineBreak) -> None:
    """`head` joined onto `tail`, in place: its words, their spans, its equations and doubts, and
    what was decided about it."""
    first, rest = tail.text or "", head.text or ""
    if first.rstrip().endswith("\u27e7"):  # (a formula ends no word)
        start, space = first, " "
    else:
        start, space = line_break(first, rest)
    shift = len(start) + len(space)
    text = start + space + rest

    def stays(a: int, b: int) -> tuple[int, int] | None:  # (a hyphen at the end may be gone)
        return (a, min(b, len(start))) if a < len(start) else None

    kept, _ = inline.moved(tail, stays, length=len(start))
    moved, _ = inline.moved(head, lambda a, b: (a + shift, b + shift), length=len(text))
    reasons = dict.fromkeys([*tail.reasons, *head.reasons, REASON_JOINED_PAGES])
    whole = tail.model_copy(
        update={
            "text": text,
            **{name: [*kept[name], *moved[name]] for name in kept},
            "later_parts": [
                *kept["later_parts"],
                LaterPart(page=head.page, at=shift, bbox=head.bbox),
                *moved["later_parts"],
            ],
            "doubts": [*tail.doubts, *head.doubts],
            "owned_glyphs": [*tail.owned_glyphs, *head.owned_glyphs],
            "reasons": list(reasons),
            "last_page": head.last_page or head.page,
        }
    )
    later = [
        e.model_copy(update={"parent_id": tail.id})
        for e in out.elements
        if e.parent_id == head.id and e.display == "inline"
    ]
    gone = {head.id, *(e.id for e in later)}
    elements: list[Element] = []
    for e in out.elements:
        if e.id not in gone:
            elements.append(whole if e.id == tail.id else e)
    # The later part's equations stand after the first part's, as layout writes them.
    own = [i for i, e in enumerate(elements) if tail.id in (e.id, e.parent_id)]
    elements[own[-1] + 1 : own[-1] + 1] = later
    out.elements = elements
    out.into = {k: tail.id if v == head.id else v for k, v in out.into.items()}
    out.into[head.id] = tail.id
    if (fix := out.fixes.pop(head.id, None)) is not None:
        out.fixes[tail.id] = _one_fix(out.fixes.get(tail.id), fix, tail)


def _one_fix(first: Fix | None, later: Fix, tail: Element) -> Fix:
    """The decision on the joined element: the first part's, with the later part's notes. (A
    later part that asks for a person is never joined, so the first part's tier stands or an
    optional note is added.)"""
    if first is None:
        return later.model_copy(update={"element_id": tail.id})
    checks = [*first.checks, *(c for c in later.checks if c not in first.checks)]
    sure = [c for c in (first.confidence, later.confidence) if c is not None]
    return first.model_copy(
        update={
            "checks": checks,
            "calls": [*first.calls, *later.calls],
            "confidence": min(sure, default=None),
            "review": later.review if first.review == "none" else first.review,
        }
    )

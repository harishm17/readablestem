"""What runs over a page break beside a page the page reader reads, written as one element.

Layout joins a paragraph over a page break from the lines it read (`layout.joins`). It cannot
where something else reads one of the two pages, so it leaves that break open
(`layout.context.PageBreak`), and this step decides it once the pages are read. The joined
element is what layout's join makes: it stands on the page it starts on, with that page's id and
box, and `Element.last_page` says where it ends; an inline equation of the later part keeps its
own id and page.

Two parts are joined only when every one of these holds; anything unclear leaves both as they are:

- **Both pages say so.** A page the reader built says it in its report
  (`continues_to_next`, `continues_from_previous`); for a page layout read, layout's own test of
  the two pages says it (`PageBreak.goes_on`). A page the image-page pass read, or that stays a
  picture, says nothing.
- **They meet at the break.** The later part is the first text on its page. The first part is
  the last of its page's running text: on a typed page the block that holds the last line of the
  text's flow as layout found it (a footnote may stand after it), on any other the last block,
  when no other block of that last run of text could go on in the later part too (a footnote
  written as a paragraph may stand under the sentence that does: which one goes on is not known).
  A figure or a table may stand between them, as in layout's join: they float to the top or the
  foot of a page. No heading or display equation does.
- **They are one text.** Two paragraphs, or a list item and the rest of it: words layout's test
  says are the rest, or that stand with no marker of their own after an item whose marker layout
  read (the reader writes such words as an item too, as every item gets a marker; one with a
  printed label, a level deeper or in another language is an item of its own), made the same
  way (`medium`, `role`), whose words go on by layout's test (`joins.text_goes_on`).
- **Nobody has to look at either part.** A decision shows the picture of the page its element
  stands on, and that picture takes the place of the words when the reading is refused: a part with
  a required decision stays on its page. So does a later part with a doubt or a note that the first
  part does not have.

A table is never joined: its later part stays on its page and is marked as the rest of the one
before (`REASON_CONTINUED`, `_table_goes_on`), and is written under that one's header rows
(`assemble_tables.carry_headers`).

Where neither page was built after all (the reader's answer could not be used), layout's test alone
decides, as it does for any two pages layout read.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import takewhile

from readablestem.core import inline, triage
from readablestem.core.types import BBox, Element, Fix, Kind, LaterPart
from readablestem.pipeline import image_page
from readablestem.pipeline.assemble_tables import rebuilt_grid, repeats_header
from readablestem.pipeline.layout.context import PageBreak
from readablestem.pipeline.layout.elements import REASON_JOINED_PAGES
from readablestem.pipeline.layout.joins import text_goes_on
from readablestem.pipeline.layout.shared import REASON_CONTINUED
from readablestem.pipeline.page_reader_build import OMITTED_WORDS_REASON, PageReport

_TEXT = (Kind.PARAGRAPH, Kind.LIST_ITEM)
_FLOATS = (Kind.FIGURE, Kind.TABLE)
LineBreak = Callable[[str, str], tuple[str, str]]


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
    breaks: Mapping[int, PageBreak],
    line_break: LineBreak,
    typed: Collection[int],
    kept: Collection[int],
    boxes: Mapping[int, BBox],
) -> Joined:
    """`elements` in reading order, with what goes on over a page break joined, and a table that
    goes on over one marked. `built`: the
    pages read in place of layout; `typed`: the pages whose text layout read whole, so that its
    `breaks` say where their text ends and starts; `kept`: the pages that stay a picture;
    `boxes`: each page's own box (a block with that box was not placed on its page)."""
    out = Joined(list(elements), dict(fixes))
    pages = {e.page for e in elements}
    # The last break first: a paragraph over three pages is then joined from its end, and the
    # part that is the whole of the middle page already holds the rest.
    for page in sorted(pages, reverse=True):
        if page + 1 not in pages or page in kept or page + 1 in kept:
            continue
        found = _parts(out, page, built, breaks.get(page), typed, boxes)
        if found is not None:
            _merge(out, *found, line_break)
        elif (part := _table_goes_on(out, page, built)) is not None:
            marked = part.model_copy(update={"reasons": [*part.reasons, REASON_CONTINUED]})
            out.elements[out.elements.index(part)] = marked
    if out.into:
        out.elements = [e.model_copy(update={"order": i}) for i, e in enumerate(out.elements)]
    return out


def _parts(
    out: Joined,
    page: int,
    built: Mapping[int, image_page.Built],
    at: PageBreak | None,
    typed: Collection[int],
    boxes: Mapping[int, BBox],
) -> tuple[Element, Element] | None:
    """The two parts of what runs over the break after `page`, or None."""
    read = [n for n in (page, page + 1) if n in built]
    if len(read) < 2 and (at is None or not at.goes_on or any(n not in typed for n in read)):
        return None  # layout's test, on a page whose text it read whole
    if not all(_says_so(built[n], to_next=n == page) for n in read):
        return None
    by_id = {e.id: e for e in out.elements}
    before, after = (_blocks(out, n, built) for n in (page, page + 1))
    first = next((e for e in after if e.kind not in _FLOATS), None)
    tail: Element | None
    head = first
    if page not in built:
        tail = by_id.get(at.tail_id) if at is not None else None
    elif page in typed:
        holds = [e for e in before if at is not None and _holds(e, at.tail, boxes[page])]
        tail = holds[-1] if holds else None
    else:
        run = takewhile(lambda e: e.kind in (*_TEXT, *_FLOATS), reversed(before))
        text = [e for e in run if e.kind in _TEXT]
        tail = text[0] if text else None
        rest = (first.text or "") if first is not None else ""
        if any(text_goes_on(e.text or "", rest) for e in text[1:]):
            return None
    if page + 1 not in built:
        head = by_id.get(at.head_id) if at is not None else None
    unmarked = at is not None and at.unmarked and len(read) == 2
    if tail is None or head is None or tail.kind not in _TEXT:
        return None
    if head.kind is not Kind.PARAGRAPH:  # an item: the rest of one, or one of its own?
        if not unmarked or head.kind is not tail.kind or head.id in built[page + 1].labelled:
            return None
        if (head.list_level or 1) > (tail.list_level or 1):
            return None
    if read:
        if head is not first:
            return None
        # (a paragraph that began on an earlier page is all there is of this one's flow)
        below = before[before.index(tail) + 1 :] if tail in before else before
        if any(e.kind not in (*_TEXT, *_FLOATS) for e in below):
            return None
    # (a scan has no layout to ask: there the reports of both pages and the words say it)
    if tail.kind is Kind.LIST_ITEM and at is not None and not (unmarked or at.goes_on):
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


def _holds(element: Element, point: tuple[float, float], page: BBox) -> bool:
    """Does the element's own box hold the point? No when it was never placed (it has the
    page's box)."""
    x0, y0, x1, y1 = element.bbox
    return element.bbox != page and x0 <= point[0] <= x1 and y0 <= point[1] <= y1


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

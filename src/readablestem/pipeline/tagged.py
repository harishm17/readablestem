"""What a tagged PDF says about its own structure: heading levels and figure alt text.

A PDF exported from Word or PowerPoint with "tag" turned on carries a structure tree: each
heading is an `H1` to `H6` element, each picture a `Figure` element with the author's
`Alt` text and a `BBox`. `source_facts` counts them for the before/after card; this module
uses them as proposals (T2-18, docs/layout.md "Tagged PDFs"):

- a tagged heading is evidence for the line it covers (`REASON_TAGGED`, "tagged heading
  h2"): the line is a heading even in body-size regular type, and its level is the tag's.
  The tag is the author's own statement, so a heading with it is not an uncertain one
  (`heading_step`). Only a line whose text is the tag's text is touched; a tag over text
  that layout split or joined differently is ignored.
- a picture's alt text goes onto the figure element (`Element.source_alt`) when it says
  something (`validate.check_alt` finds no error; Word's "A picture containing text,
  Description automatically generated" and "Picture 3" are placeholders that do not).
  The figure step shows it to the model as context and offers it to a reviewer when the
  model gives no usable description. It never goes into the output on its own.

Reading never fails a conversion: a PDF whose tags cannot be read gives none. Headings and
figures come from the one reader of the structure tree (`layout.stated`): the file's tree is
read from the private key it was moved to (`core.structure_move`), never by MuPDF. A heading is an
element whose standard type (the roles mapped) is `H1` to `H6`, with the characters its own marked
sequences own, whatever level the rest of the page can be stated at (`stated.tags`). One whose own
characters the page cannot tell from another element's is left out and counted
(`TaggedPdf.headings_left_out`); one whose element holds no text is counted apart
(`TaggedPdf.headings_empty`), since there was nothing to say of it.
"""

from __future__ import annotations

import contextlib
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

import pymupdf

from readablestem.core import structure_move
from readablestem.core.types import BBox, Element, Kind
from readablestem.pipeline import layout, validate
from readablestem.pipeline.layout import REASON_TAGGED, stated

log = logging.getLogger(__name__)

MAX_HEADING_CHARS = 200  # a tag over a longer paragraph is a tagging slip, not a heading
MIN_OVERLAP = 0.3  # share of the smaller box a figure and its tag must share
# Word and PowerPoint fill an empty alt text with a sentence like this one.
_AUTO_ALT = re.compile(r"description automatically generated|alt text for this image", re.I)


@dataclass(frozen=True)
class TaggedHeading:
    page: int
    level: int
    text: str


@dataclass(frozen=True)
class TaggedFigure:
    page: int
    alt: str
    bbox: BBox | None  # in the displayed frame, None when the tag has none
    alt_cut: bool = (
        False  # the tag's alt was longer than `stated.MAX_ALT_CHARS`: `alt` is its start
    )


@dataclass
class TaggedPdf:
    """What the tags of the analysed pages say. `unread` is the 0-based pages whose figures were
    not read (the reader gave up on the page's work, MuPDF could not run it, or the file could
    not be opened): `figures` is then not all the figures with alt text the pages hold, and a
    count made from it is not a count (`alt_count`). `headings_left_out` counts the stated
    headings that are not in `headings` for want of text the page could not give: its
    characters are ambiguous (another element may have painted them), or the page could not be
    read and its own sequences name them (a page in `unread` whose `ParentTree` could not be
    read counts none). That is a loss. `headings_empty` counts those whose element holds no
    text: nothing to say, and no loss. The counts go with the job's step facts
    (`core.types.TagFacts`), which the worker logs once."""

    headings: list[TaggedHeading] = field(default_factory=list)
    figures: list[TaggedFigure] = field(default_factory=list)
    unread: list[int] = field(default_factory=list)
    headings_left_out: int = 0  # stated headings with text the page could not give
    headings_empty: int = 0  # stated headings whose element holds no text

    @property
    def alt_cut(self) -> int:
        """How many figures' alt texts were cut at `stated.MAX_ALT_CHARS` characters. An alt that
        long fails `usable_alt` (`validate.ALT_MAX_CHARS`) whether or not it is cut, so none of
        them is used; the count is the fact that what was read is not all the tags say."""
        return sum(1 for figure in self.figures if figure.alt_cut)

    @property
    def alt_count(self) -> int | None:
        """How many figures with alt text the analysed pages hold; None where some page's
        figures were not read, since the figures that were are then not all of them."""
        return None if self.unread else len(self.figures)

    def __bool__(self) -> bool:
        return bool(self.headings or self.figures)


def _key(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


# --------------------------------------------------------------------------- reading


def _key_of(doc: pymupdf.Document, xref: int, key: str) -> tuple[str, str]:
    try:
        kind, value = doc.xref_get_key(xref, key)
    except Exception:
        return "null", ""
    return str(kind), str(value)


def read(pdf_bytes: bytes, pages: Iterable[int]) -> TaggedPdf:
    """The tagged headings and figure alt texts of the analysed `pages` (0-based); empty
    for an untagged PDF. Never raises. Holds layout's PyMuPDF lock."""
    wanted = set(pages)
    lock = getattr(layout, "_LOCK", None)
    with lock if lock is not None else contextlib.nullcontext():
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_display_warnings(False)
        try:
            doc = structure_move.open_for_pages(pdf_bytes)
        except Exception as exc:
            log.warning("tagged: the PDF could not be opened: %s", type(exc).__name__)
            return TaggedPdf(unread=sorted(wanted))
        try:
            kind, value = _key_of(doc, doc.pdf_catalog(), "MarkInfo/Marked")
            kind_root, _ = _key_of(doc, doc.pdf_catalog(), structure_move.PRIVATE_KEY)
            if not (kind == "bool" and value.strip() == "true") or kind_root == "null":
                return TaggedPdf()
            tagged = TaggedPdf()
            figures: list[tuple[int, TaggedFigure]] = []
            for number in sorted(wanted):
                if 0 <= number < doc.page_count:
                    page = doc[number]
                    try:
                        found = stated.tags(page)  # one read of the page's tree: both
                    except Exception as exc:  # one page's tags unreadable: the others count
                        log.warning("tagged: a page could not be read: %s", type(exc).__name__)
                        tagged.unread.append(number)
                        continue
                    if stated.unread(page):
                        tagged.unread.append(number)
                    figures.extend(
                        (figure.xref, TaggedFigure(number, figure.alt, figure.bbox, figure.alt_cut))
                        for figure in found.figures
                        if figure.alt.strip()
                    )
                    tagged.headings.extend(
                        TaggedHeading(number, level, text) for level, text in found.headings
                    )
                    tagged.headings_left_out += found.left_out
                    tagged.headings_empty += found.empty
            tagged.figures = [tag for _, tag in sorted(figures, key=lambda item: item[0])]
            return tagged
        except Exception as exc:
            log.warning("tagged: the PDF could not be read: %s", type(exc).__name__)
            return TaggedPdf(unread=sorted(wanted))
        finally:
            doc.close()
            pymupdf.TOOLS.reset_mupdf_warnings()


# -------------------------------------------------------------------------- applying


def _overlap(a: BBox, b: BBox) -> float:
    """Share of the smaller box that both boxes cover."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return (w * h) / smaller if smaller > 0 else 0.0


def usable_alt(alt: str) -> str | None:
    """The tag's alt text cleaned, or None when it says nothing (a placeholder, a file
    name, a sentence the program wrote for the author) or fails an error check."""
    text = validate.clean_alt(alt)
    if not text or _AUTO_ALT.search(text):
        return None
    if validate.has_errors(validate.check_alt(text, decorative=False)):
        return None
    return text


def apply(elements: list[Element], tagged: TaggedPdf) -> list[Element]:
    """The elements with the PDF's tags put on them (see the module docstring)."""
    if not tagged:
        return elements
    updates: dict[str, dict] = {}
    for heading in tagged.headings:
        wanted = _key(heading.text)
        match = next(
            (
                e
                for e in elements
                if e.page == heading.page
                and e.id not in updates
                and e.kind in (Kind.HEADING, Kind.PARAGRAPH)
                and e.text
                and len(e.text) <= MAX_HEADING_CHARS
                and _key(e.text) == wanted
            ),
            None,
        )
        if match is None:
            continue
        reason = f"{REASON_TAGGED}{heading.level}"
        update: dict = {"reasons": [*match.reasons, reason]}
        if match.kind == Kind.PARAGRAPH:
            update["kind"] = Kind.HEADING
        updates[match.id] = update
    figures = [e for e in elements if e.kind == Kind.FIGURE]
    for tag in tagged.figures:
        text = usable_alt(tag.alt)
        if text is None:
            continue
        on_page = [e for e in figures if e.page == tag.page and e.id not in updates]
        if tag.bbox is not None:
            best = max(on_page, key=lambda e: _overlap(e.bbox, tag.bbox or e.bbox), default=None)
            if best is not None and _overlap(best.bbox, tag.bbox) >= MIN_OVERLAP:
                updates[best.id] = {"source_alt": text}
        elif len(on_page) == 1 and sum(1 for t in tagged.figures if t.page == tag.page) == 1:
            updates[on_page[0].id] = {"source_alt": text}
    return [e.model_copy(update=updates[e.id]) if e.id in updates else e for e in elements]

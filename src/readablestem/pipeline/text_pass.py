"""The text pass: links, cross-references, language, coloured and struck text (pipeline 0.4.0).

It runs once per conversion, right after layout (`run._convert`, after
`_with_page_images`, before any step), reads the PDF once more for what layout does not
keep, and adds to the elements without changing their text or anything a model sees:

- `Element.links`, "uri" and "internal": the PDF's own link annotations
  (`page_links.links_of`). Web and email links (http, https, mailto) are kept as they are;
  a link to a place in this document points at the element there (`target_id`), or, where its
  words are a reference by number, at the one thing with that number (`to_the_number`); any
  other link (ftp, a file, a program to launch) is dropped and its text stays, with the
  notice `link_scheme_dropped`. URLs are never fetched.
- `Element.links`, "typed": a web address ("https://...", "http://...", "www....") or an
  email address typed in the text with no link in the file, checked by `is_safe_href`, the
  punctuation that ends a sentence left out of it.
- `Element.links`, "crossref": "Figure 2.3", "Fig. 2", "Table 1", "Equation (3)",
  "Eq. 3", "Eqs. (3) and (4)", and a bare "(3)" only when a display equation has exactly
  that number printed beside it (and not at the start of a paragraph, where it numbers
  the paragraph). Each links to the one figure, table or equation with that number; a
  number that two targets share, or none has, gets no link. The same for "Section 3.2"
  (a heading that starts with that number), "Chapter 4" (a heading "Chapter 4"), "Appendix A"
  and "Appendix B.2" (a heading "Appendix A", or "B.2 Title"), and
  "Theorem 2.1", "Lemma", "Proposition", "Corollary", "Definition" and "Example" (a
  paragraph or heading that starts with that label and number). A reference inside its own
  target is not linked.
  A Word or LaTeX document has no pages, glyphs or link annotations, so only these two kinds
  of link are made for it (`source_links`, called by `source.convert`), after the links its
  reader made from the file (web and mail links, and an internal link where the file itself
  refers to a place in it: a LaTeX reference, equation reference or citation), which are kept as
  they are.
- `DocumentResult.lang` and `lang_source`: the language chosen at upload ("user"), else
  detected from the body text ("detected", notice `lang_detected`; "pdf" when the PDF's own
  /Lang names the same language; `lang_mixed` when no language holds 60% of the letters),
  else the PDF's /Lang when the text is too short to say ("pdf"), else "en" ("default",
  notice `lang_assumed`); and `Element.lang` on a paragraph or list item confidently in
  another language (`pipeline.language`).
- the notice `colour_used`: text printed in a colour other than the body's is found and
  counted, not kept (the output uses its own colours), and one notice for the document
  gives how many passages are coloured.
- `Element.runs`, "highlight": words a Highlight annotation covers, or a colour of its own
  printed in a rectangle one line high behind them (`highlight_runs`; written as `<mark>`).
- the notice `link_text_unclear` for a link whose text says nothing on its own ("click
  here", a long bare URL with next to no text around it).
- `Element.runs`, "deleted": text the page strikes through, a cancelled date on a
  syllabus, with the notice `struck_text`. A thin horizontal line or bar crosses glyphs
  of one row where a strikeout does (`struck_glyphs`), or a StrikeOut annotation covers
  them. A line under the baseline is an underline and a line under blanks is a blank to
  fill in: neither crosses a glyph's middle, so neither is struck text. The words stay in
  the text; the run only marks them (`pipeline.inline_text` writes `<del>`).

Every notice is optional ("Worth a look"); nothing here adds a decision.

How a rectangle on the page becomes offsets into `Element.text`: layout does not keep
where each character of an element's text was printed (the text is cleaned, joined
across lines and dehyphenated), so the pass reads the page's glyphs again
(`pdf_pages.page_glyphs`, with their colours) and aligns the element's text with the
glyphs inside its box (`align`: `difflib.SequenceMatcher` on the characters, spaces and
inline markers left out). A link covers the characters whose glyph box is at least half
inside its rectangle (`MIN_GLYPH_OVERLAP`), so a rectangle that grazes the next word does
not take it; a character the alignment cannot place is never linked or coloured on its
own. A link never covers an inline equation (a wide equation is a tab stop of its own,
and a tab stop cannot sit inside a link): it is split around it.

Privacy: notices are codes, pages and element ids; the log gets exception types only.
"""

from __future__ import annotations

import bisect
import contextlib
import logging
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Literal, get_args
from urllib.parse import urlsplit

import pymupdf

from readablestem.core.page_checks import make
from readablestem.core.types import (
    IMAGE_PAGE_ORIGINAL_REASON,
    IMAGE_PAGE_REASON,
    INLINE_MARKER_RE,
    BBox,
    DocumentResult,
    Element,
    Kind,
    LangSource,
    Link,
    Notice,
    Run,
    is_safe_href,
)
from readablestem.pipeline import (
    contrast,
    glyph_boxes,
    inline_text,
    language,
    page_links,
    page_type,
    pdf_pages,
    strike_rule,
)
from readablestem.pipeline import notices as notice_rules
from readablestem.pipeline.pdf_pages import FormField, Glyph, Highlight, Strike
from readablestem.pipeline.pdf_pages.glyphs import clean_text
from readablestem.pipeline.pdf_pages.headings import heading_number

log = logging.getLogger(__name__)

# Text that can carry links (the assembler writes these through `inline_text`).
LINK_KINDS = (Kind.PARAGRAPH, Kind.LIST_ITEM, Kind.HEADING)
# Running text: cross-references, colour runs and passage languages.
RUNNING_KINDS = (Kind.PARAGRAPH, Kind.LIST_ITEM)

MIN_GLYPH_OVERLAP = 0.5  # share of a glyph's box inside a link rectangle to be linked
STRUCK_RULE_SHARE = 0.6  # a drawn mark this share of a table's width is a border, not a strike
STRUCK_SIZE_SHARE = 0.8  # struck glyphs smaller than this share of the median size do not count
STRUCK_CELL_CHARS = 2  # letters or digits struck in a table for `struck_not_kept`
BOX_SLACK = 1.5  # pt: a glyph belongs to an element when its centre is this close to its box
TARGET_SLACK = 2.0  # pt: a destination point this close to an element's box is on it
TARGET_X_SLACK = 6.0  # pt: ... and this close in x is in its column
MAX_ALIGN_CHARS = 20_000  # longer texts are not aligned (cost; no real paragraph is this long)

# Link text that says nothing on its own (WCAG 2.4.4), compared case-folded with the
# punctuation around it removed; and a bare URL longer than `LONG_URL_CHARS` as the whole
# link text, when its element has fewer than `URL_CONTEXT_WORDS` other words. A URL after
# a reference ("Smith (2024). Title. Retrieved from https://...") or inside a sentence has
# its purpose given by the text around it, so a reference list is not flagged entry by
# entry.
UNCLEAR_LINK_TEXT = frozenset(
    {
        "click",
        "click here",
        "click this link",
        "go",
        "here",
        "link",
        "more",
        "read more",
        "see here",
        "this",
        "this link",
        "this page",
    }
)
LONG_URL_CHARS = 40
URL_CONTEXT_WORDS = 3
_URL_TEXT = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_CONTEXT_WORD = re.compile(r"[^\W\d_]{2,}")


# ============================================================================ PDF reading


@dataclass(frozen=True)
class PdfLink:
    """One link annotation, in display coordinates (the frame of `Element.bbox`).

    `kind`: "uri" (`uri` is the address, safe or not), "goto" (a place in this document:
    `dest_page`, and `dest_point` when the PDF gives one) or "other" (a file, a program,
    another PDF, a named action)."""

    page: int
    rect: BBox
    kind: Literal["uri", "goto", "other"]
    uri: str | None = None
    dest_page: int | None = None
    dest_point: tuple[float, float] | None = None


@dataclass(frozen=True)
class PdfMark:
    """One reviewer's annotation of a page with a comment to carry (`NOTE_ANNOTS`), in display
    coordinates. `parent` is the xref of the annotation it replies to (/IRT), `replaces` says
    the file calls a caret a replacement of the text struck out beside it."""

    page: int
    xref: int
    kind: str  # the annotation's type, as PyMuPDF names it ("Text", "Highlight", "Caret")
    box: BBox
    contents: str
    parent: int | None = None
    replaces: bool = False


@dataclass
class PdfText:
    """What the text pass reads from the PDF itself: /Lang (when present and well formed),
    the link annotations and, per page, the glyphs with their colours."""

    lang: str | None = None
    links: dict[int, list[PdfLink]] = field(default_factory=dict)
    glyphs: dict[int, list[Glyph]] = field(default_factory=dict)
    annotations: int = 0  # link annotations of any kind on the analysed pages
    # Per page, the marks that may strike text through and the ones that may highlight it
    # (`pdf_pages.page_paint`).
    strikes: dict[int, list[Strike]] = field(default_factory=dict)
    highlights: dict[int, list[Highlight]] = field(default_factory=dict)
    # Per page, its fillable fields (`pdf_pages.take_form_fields`): the notice, and the value of a
    # filled field as the run that says it is one.
    fields: dict[int, list[FormField]] = field(default_factory=dict)
    # Per page, the annotations that carry a comment, and the names of the files attached to
    # the PDF (embedded files, and files attached to a page), which are not converted.
    marks: dict[int, list[PdfMark]] = field(default_factory=dict)
    attachments: list[str] = field(default_factory=list)
    attachment_count: int = 0


def _catalog_lang(doc: pymupdf.Document) -> str | None:
    try:
        kind, value = doc.xref_get_key(doc.pdf_catalog(), "Lang")
    except Exception:  # a malformed catalog is a missing /Lang
        return None
    if kind not in ("string", "name"):
        return None
    return language.document_tag(value.strip().lstrip("/"))


def _pdf_links(
    doc: pymupdf.Document, number: int, annotations: list[dict], pages: set[int]
) -> list[PdfLink]:
    """The page's link annotations (`page_links.links_of`) as the pass uses them; links to a
    page that was not analysed, and named actions ("next page"), are left out."""
    out: list[PdfLink] = []
    for raw in annotations:
        rect = raw.get("from")
        if rect is None:
            continue
        box = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
        kind = raw.get("kind")
        if kind == pymupdf.LINK_URI:
            out.append(PdfLink(number, box, "uri", uri=str(raw.get("uri") or "")))
            continue
        dest = raw.get("page")
        if kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED) and isinstance(dest, int):
            if dest not in pages:
                continue  # a page that was not converted: nothing to point at
            point = raw.get("to")
            spot: tuple[float, float] | None = None
            if point is not None and kind == pymupdf.LINK_GOTO:
                spot = (float(point.x), float(point.y))  # already display coordinates
            elif point is not None:  # a named destination: PDF coordinates (y up)
                target = doc[dest]
                shown = pymupdf.Point(point) * target.transformation_matrix
                shown = shown * target.rotation_matrix
                spot = (float(shown.x), float(shown.y))
            out.append(PdfLink(number, box, "goto", dest_page=dest, dest_point=spot))
            continue
        if kind == pymupdf.LINK_NAMED and dest is None:
            continue  # a named action ("next page"): no address and nothing to keep
        out.append(PdfLink(number, box, "other"))
    return out


# Annotations whose /Contents is a comment to carry: the marks on text, the shapes and lines
# round it, the sticky note and the caret. A text box (FreeText) is not one, it is page text
# and is read as such; a popup is the window of its parent's comment, so each comment is read
# once; an attached file's /Contents is a label for the file, which the notice names.
NOTE_ANNOTS = page_type.ANNOTATION_ART - {
    pymupdf.mupdf.PDF_ANNOT_FREE_TEXT,
    pymupdf.mupdf.PDF_ANNOT_POPUP,
    pymupdf.mupdf.PDF_ANNOT_SOUND,
    pymupdf.mupdf.PDF_ANNOT_FILE_ATTACHMENT,
}
_NOT_SHOWN = pymupdf.mupdf.PDF_ANNOT_IS_HIDDEN | pymupdf.mupdf.PDF_ANNOT_IS_NO_VIEW
MAX_MARKS_PER_PAGE = 500  # a page is not read for more comments than any reviewer writes
MAX_NOTE_CHARS = 10_000
MAX_ATTACHMENT_NAMES = 20  # names kept for the notice; the count says how many there are
ATTACHMENT_NAME_CHARS = 120
REASON_NOTE = "annotation note"  # `Element.reasons` of a paragraph made from a comment
NOTE_LEAD = "Note on the page: "
# A caret this near a struck-out passage (pt) is the replacement of that passage.
CARET_REACH = 14.0


def _xref_value(doc: pymupdf.Document, xref: int, key: str) -> tuple[str, str]:
    try:
        return doc.xref_get_key(xref, key)
    except Exception:  # a broken object has no such key
        return ("null", "null")


def page_marks(doc: pymupdf.Document, page: pymupdf.Page) -> tuple[list[PdfMark], list[str], int]:
    """The comments of the page's annotations (`NOTE_ANNOTS`, not hidden), in the file's
    order and the display frame, and the names of the files attached to it (a file
    attachment annotation) with their count. A hidden annotation is not shown to a sighted
    reader, so it is not read. The caller holds `_LOCK`; the page has been turned
    (`page_type.turn_page`)."""
    if page.first_annot is None:
        return [], [], 0
    found: list[tuple[int, str, tuple[float, ...], str, int | None, bool]] = []
    names: list[str] = []
    attached = 0
    turned = page.rotation  # an annotation's box is read in unrotated space
    page.set_rotation(0)
    try:
        annots = [a for a in page_type.annotations(page) if not a.flags & _NOT_SHOWN]
        kinds = {a.xref: a.type[1] for a in annots}
        for annot in annots:
            if annot.type[0] == pymupdf.mupdf.PDF_ANNOT_FILE_ATTACHMENT:
                attached += 1
                with contextlib.suppress(Exception):  # a broken attachment is counted, unnamed
                    names.append(_file_name(annot.file_info.get("filename") or ""))
            if annot.type[0] not in NOTE_ANNOTS or len(found) >= MAX_MARKS_PER_PAGE:
                continue
            words = clean_text(str(annot.info.get("content") or ""))[:MAX_NOTE_CHARS]
            if not words:
                continue
            kind, value = _xref_value(doc, annot.xref, "IRT")
            parent = (
                int(value.split()[0]) if kind == "xref" and value.split()[0].isdecimal() else None
            )
            replaces = annot.type[1] == "Caret" and (
                _xref_value(doc, annot.xref, "IT")[1] == "/Replace"
                or (parent is not None and kinds.get(parent) == "StrikeOut")
            )
            found.append((annot.xref, annot.type[1], tuple(annot.rect), words, parent, replaces))
    finally:
        page.set_rotation(turned)
    turn = page.rotation_matrix
    number = page.number or 0
    marks = [
        PdfMark(number, xref, kind, _display_box(rect, turn), words, parent, replaces)
        for xref, kind, rect, words, parent, replaces in found
    ]
    return marks, names, attached


def _display_box(rect: Sequence[float], turn: pymupdf.Matrix) -> BBox:
    box = pymupdf.Rect(rect) * turn
    return (float(box.x0), float(box.y0), float(box.x1), float(box.y1))


def _file_name(raw: str) -> str:
    return clean_text(raw)[:ATTACHMENT_NAME_CHARS] or "(no name)"


def embedded_files(doc: pymupdf.Document) -> tuple[list[str], int]:
    """The names of the files embedded in the PDF (at most `MAX_ATTACHMENT_NAMES`) and how
    many there are. A file in a PDF is never opened here."""
    try:
        count = doc.embfile_count()
        names = []
        for name in doc.embfile_names()[:MAX_ATTACHMENT_NAMES]:
            try:
                names.append(_file_name(doc.embfile_info(name).get("filename") or name))
            except Exception:  # an entry that cannot be read is counted, unnamed
                names.append("(no name)")
        return names, count
    except Exception:  # a broken name tree: nothing to say
        return [], 0


def read_pdf(pdf_bytes: bytes, pages: Iterable[int]) -> PdfText:
    """/Lang, links and glyphs of the analysed pages (0-based).

    Glyphs are read on every page: they carry the colour, weight, slant and pitch of each
    character (`style_runs`, `colour_runs`), where links and strikes need them too.
    `pdf_pages.page_facts.read` has already rendered these pages in its crash probe, so reading
    them in this process is safe; PyMuPDF is not thread-safe, so this holds the lock of
    `pdf_pages` like every other PyMuPDF call. Raises whatever PyMuPDF raises.
    """
    wanted = sorted(set(pages))
    found = PdfText()
    with pdf_pages._LOCK:
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_display_warnings(False)
        try:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            try:
                found.lang = _catalog_lang(doc)
                found.attachments, found.attachment_count = embedded_files(doc)
                in_doc = {p for p in wanted if 0 <= p < doc.page_count}
                for number in sorted(in_doc):
                    page_type.turn_page(doc[number])  # layout's display frame
                    fields = pdf_pages.take_form_fields(doc[number])  # before the glyphs are read
                    if fields:
                        found.fields[number] = fields
                    marks, names, attached = page_marks(doc, doc[number])
                    if marks:
                        found.marks[number] = marks
                    found.attachment_count += attached
                    found.attachments += names[
                        : max(0, MAX_ATTACHMENT_NAMES - len(found.attachments))
                    ]
                    annotations = page_links.links_of(doc[number])
                    found.annotations += len(annotations)
                    links = _pdf_links(doc, number, annotations, in_doc)
                    if links:
                        found.links[number] = links
                    glyphs = found.glyphs[number] = pdf_pages.page_glyphs(doc[number])
                    strikes, lit = pdf_pages.page_paint(doc[number], drawn=bool(glyphs))
                    if lit:
                        found.highlights[number] = lit
                    if strikes:
                        strikes = drawn_strikes(doc[number], strikes, found.glyphs[number])
                    if strikes:
                        found.strikes[number] = strikes
            finally:
                doc.close()
        finally:
            pymupdf.TOOLS.reset_mupdf_warnings()  # the warning store can quote the PDF
    return found


def link_count(doc: pymupdf.Document, pages: Iterable[int]) -> int:
    """Link annotations (of any kind) on these 0-based pages of an open PyMuPDF document:
    `SourceFacts.links`. The caller holds layout's lock."""
    return sum(len(page_links.links_of(doc[n])) for n in set(pages) if 0 <= n < doc.page_count)


# ============================================================================ alignment


def _marker_ranges(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in INLINE_MARKER_RE.finditer(text)]


def _places(spans: Iterable[tuple[int, int]]) -> set[int]:
    """Every place in the text that one of `spans` takes up."""
    return {at for start, end in spans for at in range(start, end)}


def _by_place(spans: Iterable[tuple[int, int]]) -> defaultdict[int, list[int]]:
    """Place in the text -> which of `spans` (by number) take it up."""
    found: defaultdict[int, list[int]] = defaultdict(list)
    for i, (start, end) in enumerate(spans):
        for at in range(start, end):
            found[at].append(i)
    return found


def _touching(by_place: dict[int, list[int]], start: int, end: int) -> list[int]:
    """Which spans of `_by_place` share a place with the text from `start` to `end`, in order."""
    return sorted({i for at in range(start, end) for i in by_place.get(at, ())})


def _caseless(c: str) -> str:
    """One character without its case (a character whose lower case is longer stays itself)."""
    lower = c.lower()
    return lower if len(lower) == 1 else c


def align(text: str, glyphs: Sequence[Glyph]) -> list[int | None]:
    """For each character of `text`, the index of the glyph in `glyphs` that printed it,
    or None (spaces, inline markers, and characters the alignment could not place).

    Characters are matched as printed first. What that leaves unplaced on both sides is then
    compared without case: layout reads a small capital as the lower-case letter it stands
    for (`pdf_pages.shared.mark_small_capitals`), and the page prints a capital. Only there: a
    capital that is not in the text (a bold vector of an inline formula) must not take the
    place of the same letter in lower case beside it."""
    out: list[int | None] = [None] * len(text)
    if not text or not glyphs or len(text) > MAX_ALIGN_CHARS:
        return out
    masked = [False] * len(text)
    for start, end in _marker_ranges(text):
        masked[start:end] = [True] * (end - start)
    offsets = [i for i, c in enumerate(text) if not masked[i] and not c.isspace()]
    ours = "".join(text[i] for i in offsets)
    theirs = "".join(g.c for g in glyphs)
    for tag, a0, a1, b0, b1 in SequenceMatcher(None, ours, theirs, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(a1 - a0):
                out[offsets[a0 + k]] = b0 + k
        elif tag == "replace":
            left = "".join(map(_caseless, ours[a0:a1]))
            right = "".join(map(_caseless, theirs[b0:b1]))
            for a, b, size in SequenceMatcher(
                None, left, right, autojunk=False
            ).get_matching_blocks():
                for k in range(size):
                    out[offsets[a0 + a + k]] = b0 + b + k
    return out


def _centre_in(box: BBox, area: BBox, slack: float) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return area[0] - slack <= x <= area[2] + slack and area[1] - slack <= y <= area[3] + slack


def _overlaps(a: BBox, b: BBox, slack: float = 0.0) -> bool:
    across = a[0] <= b[2] + slack and b[0] <= a[2] + slack
    return across and a[1] <= b[3] + slack and b[1] <= a[3] + slack


class _Aligner:
    """Per element: the glyphs inside its box and the alignment of its text with them
    (computed once, only for elements that need it)."""

    def __init__(self, glyphs: dict[int, list[Glyph]]) -> None:
        self._glyphs = glyphs
        self._by_height: dict[int, _ByHeight] = {}  # by page
        self._cache: dict[str, tuple[list[Glyph], list[int | None]]] = {}

    def glyphs_in(self, element: Element) -> list[Glyph]:
        number = element.page
        page = self._glyphs.get(number, [])
        if number not in self._by_height:
            self._by_height[number] = _ByHeight(page)
        x0, y0, x1, y1 = element.bbox
        area = (x0 - BOX_SLACK, y0 - BOX_SLACK, x1 + BOX_SLACK, y1 + BOX_SLACK)
        return [page[i] for i in sorted(self._by_height[number].inside(area))]

    def of(self, element: Element) -> tuple[list[Glyph], list[int | None]]:
        if element.id not in self._cache:
            glyphs = self.glyphs_in(element)
            self._cache[element.id] = (glyphs, align(element.text or "", glyphs))
        return self._cache[element.id]


def labelled_runs[T](
    text: str,
    alignment: Sequence[int | None],
    label: Callable[[int], T | None],
    *,
    across_markers: bool,
) -> list[tuple[int, int, T]]:
    """Maximal spans of `text` whose placed characters all have the same label.

    `label(glyph index)` is the label of a placed character (None: none). Spaces and
    characters the alignment did not place neither start nor end a span, so a span runs
    from its first to its last labelled character. An inline marker ends the span unless
    `across_markers` and the characters on both sides have the same label.
    """
    runs: list[tuple[int, int, T]] = []
    current: list | None = None  # [start, end, label]
    markers = {start: end for start, end in _marker_ranges(text)}
    i = 0
    while i < len(text):
        if i in markers:
            if not across_markers and current is not None:
                runs.append((current[0], current[1], current[2]))
                current = None
            i = markers[i]
            continue
        glyph = alignment[i] if i < len(alignment) else None
        if glyph is None:
            i += 1
            continue
        value = label(glyph)
        if current is not None and value is not None and value == current[2]:
            current[1] = i + 1
        else:
            if current is not None:
                runs.append((current[0], current[1], current[2]))
            current = [i, i + 1, value] if value is not None else None
        i += 1
    if current is not None:
        runs.append((current[0], current[1], current[2]))
    return runs


# ============================================================================ links


def _covered(glyph: Glyph, rect: BBox) -> bool:
    """At least `MIN_GLYPH_OVERLAP` of the glyph's box lies inside `rect`."""
    x0, y0, x1, y1 = glyph.bbox
    area = (x1 - x0) * (y1 - y0)
    if area <= 0:
        return _centre_in(glyph.bbox, rect, 0.0)
    w = min(x1, rect[2]) - max(x0, rect[0])
    h = min(y1, rect[3]) - max(y0, rect[1])
    return w > 0 and h > 0 and w * h >= MIN_GLYPH_OVERLAP * area


def _linkable(element: Element) -> bool:
    """Does the assembler write this element with its id (so "#id" goes somewhere)?"""
    if element.kind in (Kind.HEADING, Kind.PARAGRAPH):
        return bool((element.text or "").strip())
    if element.kind is Kind.EQUATION:
        return element.display != "inline"
    if IMAGE_PAGE_ORIGINAL_REASON in element.reasons:
        return False  # the page's own picture: it holds every point of the page
    return element.kind in (Kind.LIST_ITEM, Kind.FIGURE, Kind.TABLE)


def target_at(elements: Sequence[Element], point: tuple[float, float] | None) -> Element | None:
    """The element a destination point on a page names: the one whose box holds it, else
    the nearest below it (a PDF puts a destination a little above its target, and a
    figure's at its caption, under the figure), in the point's column when one is.

    Elements above the point count double their distance. No point: the first element
    of the page."""
    candidates = [e for e in elements if _linkable(e)]
    if not candidates:
        return None
    if point is None:
        return min(candidates, key=lambda e: e.order)
    x, y = point

    def score(element: Element) -> tuple[int, float, int]:
        x0, y0, x1, y1 = element.bbox
        if y0 - TARGET_SLACK <= y <= y1 + TARGET_SLACK:
            dy = 0.0
        elif y < y0:
            dy = y0 - y
        else:
            dy = 2 * (y - y1)
        column = 0 if x0 - TARGET_X_SLACK <= x <= x1 + TARGET_X_SLACK else 1
        return column, dy, element.order

    return min(candidates, key=score)


@dataclass
class _Found:
    """Links found so far, per element id, and the notices of the ones dropped."""

    links: defaultdict[str, list[Link]] = field(default_factory=lambda: defaultdict(list))
    dropped: Counter[tuple[int, str | None]] = field(default_factory=Counter)


def _link_spans(element: Element, aligner: _Aligner, rect: BBox) -> list[tuple[int, int]]:
    glyphs, alignment = aligner.of(element)
    if not any(_covered(g, rect) for g in glyphs):
        return []
    covered = {i for i, g in enumerate(glyphs) if _covered(g, rect)}
    runs = labelled_runs(
        element.text or "",
        alignment,
        lambda i: True if i in covered else None,
        across_markers=False,
    )
    return [(start, end) for start, end, _ in runs]


def _marks_words(text: str, start: int, end: int) -> bool:
    """Is a mark laid over the page (a link's box, a drawn line) on the words `start` to `end`,
    and not only across letters of them? A slide's navigation buttons lie over its last line and
    cover a letter here and there; a mark on words covers more than half of the letters of the
    words it touches."""

    def cased(at: int) -> bool:  # (scripts written with no spaces have no words to measure)
        return 0 <= at < len(text) and (text[at].islower() or text[at].isupper())

    a, b = start, end
    while cased(a) and cased(a - 1):
        a -= 1
    while cased(b - 1) and cased(b):
        b += 1
    covered, touched = sum(map(cased, range(start, end))), sum(map(cased, range(a, b)))
    return not touched or 2 * covered > touched


def _pdf_links_onto(
    elements: list[Element], pdf: PdfText, aligner: _Aligner, found: _Found
) -> None:
    """Each PDF link annotation onto the text it covers (see the module docstring)."""
    by_page: defaultdict[int, list[Element]] = defaultdict(list)
    for element in elements:
        by_page[element.page].append(element)
    parents = {e.id: e for e in elements}
    for page, links in sorted(pdf.links.items()):
        texts = [e for e in by_page[page] if e.kind in LINK_KINDS and e.text]
        for link in links:
            spans = [
                (element, span)
                for element in texts
                if _overlaps(element.bbox, link.rect, BOX_SLACK)
                for span in _link_spans(element, aligner, link.rect)
            ]
            if link.kind == "uri" and is_safe_href(link.uri or ""):
                for element, (start, end) in spans:
                    found.links[element.id].append(
                        Link(start=start, end=end, kind="uri", href=link.uri)
                    )
            elif link.kind == "goto":
                target = target_at(by_page[link.dest_page or 0], link.dest_point)
                if target is not None and target.kind is Kind.EQUATION and target.parent_id:
                    target = parents.get(target.parent_id, target)
                for element, (start, end) in spans:
                    if target is None or target.id == element.id:
                        continue  # nowhere to go, or to itself: the text stays
                    found.links[element.id].append(
                        Link(start=start, end=end, kind="internal", target_id=target.id)
                    )
            else:  # not a web or email address: the text stays, without the link
                owner = spans[0][0].id if spans else None
                found.dropped[(page, owner)] += 1


def _tidy_links(text: str, links: list[Link]) -> list[Link]:
    """Sorted, without overlaps (the first wins), and a link split across lines (one
    annotation per line, as hyperref writes a broken URL) joined again."""
    out: list[Link] = []
    for link in sorted(links, key=lambda k: (k.start, k.end)):
        if out and link.start < out[-1].end:
            continue
        prev = out[-1] if out else None
        if (
            prev is not None
            and (prev.kind, prev.href, prev.target_id) == (link.kind, link.href, link.target_id)
            and not text[prev.end : link.start].strip()
        ):
            out[-1] = prev.model_copy(update={"end": link.end})
            continue
        out.append(link)
    return out


def visible_text(text: str, start: int, end: int) -> str:
    """The text of a span as a reader sees it (an inline equation as "[equation]")."""
    return " ".join(INLINE_MARKER_RE.sub("[equation]", text[start:end]).split())


def context_words(text: str, start: int, end: int) -> int:
    """Words of `text` outside the span [start, end): inline equations, URLs, numbers and
    single letters left out."""
    rest = INLINE_MARKER_RE.sub(" ", f"{text[:start]} {text[end:]}")
    return len(_CONTEXT_WORD.findall(_URL_TEXT.sub(" ", rest)))


def unclear_link(text: str, start: int, end: int) -> str:
    """The text of the link at [start, end) of an element's `text` when it does not say where the
    link goes, else "": "click here" and the like, or a long bare URL with fewer than
    `URL_CONTEXT_WORDS` words around it, which are counted only for one (see
    `UNCLEAR_LINK_TEXT`)."""
    plain = visible_text(text, start, end)
    if len(plain) > LONG_URL_CHARS and _URL_TEXT.fullmatch(plain.replace(" ", "")):
        return plain if context_words(text, start, end) < URL_CONTEXT_WORDS else ""
    words = re.sub(r"[^\w\s]", " ", plain.casefold())
    return plain if " ".join(words.split()) in UNCLEAR_LINK_TEXT else ""


# ============================================================================ typed addresses

# An email address typed in the text. Not after a letter, digit or sign of an address (the
# whole address is found from its start), and it ends at its last letter, so the full stop
# of a sentence is not in it.
_EMAIL_TEXT = re.compile(
    r"(?<![A-Za-z0-9_%+\-])[A-Za-z0-9][A-Za-z0-9._%+\-]*@(?:[A-Za-z0-9\-]+\.)+[A-Za-z]{2,}"
    r"(?![A-Za-z0-9\-])"
)
# A web address needs a name with a dot and letters at its end ("www.", "http://x" and
# "http://localhost" are not worth a link).
_HOST_NAME = re.compile(r"(?:[\w\-]+\.)+[^\W\d_]{2,}")
# Punctuation that ends a sentence or a quotation, never an address; a closing bracket ends
# one only when its opening bracket is not in the address ("(see https://x.org/a)").
_ADDRESS_END = ".,;:!?'\"\u2019\u201d\u00bb\u2026>"
_OPENER = {")": "(", "]": "[", "}": "{"}


def _address_end(text: str, start: int, end: int) -> int:
    """Where the address that `_URL_TEXT` found at [start, end) really ends: before an
    inline equation and before the punctuation that follows it."""
    if marker := INLINE_MARKER_RE.search(text, start, end):
        end = marker.start()
    while end > start:
        last = text[end - 1]
        if last in _ADDRESS_END or (
            last in _OPENER and text.count(last, start, end) > text.count(_OPENER[last], start, end)
        ):
            end -= 1
        else:
            break
    return end


def typed_addresses(
    text: str, taken: Sequence[Link] = (), wraps: Callable[[int], bool] | None = None
) -> list[Link]:
    """Links for the web and email addresses typed in one element's text that the file
    gives no link: "https://...", "http://...", "www...." and "name@host.tld". The text is
    as layout joined it, so an address broken across a line end is whole only where layout
    joined it without a space. `wraps(offset)`: does the page go to a new line there with
    the text going on (`_wraps`)? A web address that stops there may be the first part of a
    longer one, so it gets no link and stays the plain text it was. Each link passes
    `is_safe_href`; none overlaps a `taken` link or an inline marker."""
    candidates: list[tuple[int, int, str]] = []
    for match in _URL_TEXT.finditer(text):
        start = match.start()
        if start and text[start - 1].isalnum():
            continue  # the end of a longer word, not an address
        if wraps is not None and wraps(match.end()):
            continue  # cut by the line: a link to the first part would go somewhere else
        end = _address_end(text, start, match.end())
        shown = text[start:end]
        href = shown if shown.lower().startswith("http") else f"https://{shown}"
        if is_safe_href(href) and _HOST_NAME.fullmatch(urlsplit(href).hostname or ""):
            candidates.append((start, end, href))
    for match in _EMAIL_TEXT.finditer(text):
        href = f"mailto:{match.group()}"
        if is_safe_href(href):
            candidates.append((match.start(), match.end(), href))
    if not candidates:
        return []
    covered = _places([*((k.start, k.end) for k in taken), *_marker_ranges(text)])
    found: list[Link] = []
    for start, end, href in sorted(candidates, key=lambda c: (c[0], -c[1])):
        if not covered.isdisjoint(range(start, end)):
            continue  # on a link of the file, or on maths; or inside the address before it
        found.append(Link(start=start, end=end, kind="typed", href=href))
        covered.update(range(start, end))
    return found


# ============================================================================ cross-references

# A reference word, then a number, then more numbers joined by "," "and" "or" "&" "to" or a
# dash ("Eqs. (3) and (4)", "Figures 2, 3 and 5"). Equation numbers may be bracketed.
_NUMBER = r"\(\s*\d+(?:[.\-]\d+)*[a-z]?\s*\)|\d+(?:[.\-]\d+)*[a-z]?"
_JOIN = r"\s*(?:,|and|or|&|to|\u2013|-)\s*"
# "Example" only with a capital: "for example 3 of them" is not a reference.
_REF_WORDS = (
    r"figures?|figs?\.|tables?|equations?|eqns?\.?|eqs?\.?"
    r"|sections?|secs?\.|\u00a7\u00a7?|chapters?|ch\."
    r"|theorems?|thm\.?|lemmas?|propositions?|prop\.|corollar(?:y|ies)|cor\."
    r"|definitions?|defs?\.|(?-i:Examples?)"
)
CROSSREF = re.compile(
    rf"(?<!\w)(?P<word>{_REF_WORDS})\s*"
    rf"(?P<first>{_NUMBER})(?P<rest>(?:{_JOIN}(?:{_NUMBER}))*)(?![\w.]?\w)",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(_NUMBER, re.IGNORECASE)
# "Appendix A", "Appendix B.2", "Appendices A and B": the number of an appendix is a capital letter
# (or a digit), so the pattern is its own and "Table A" is not a reference.
_APPENDIX_NUMBER = r"(?-i:[A-Z])(?:\.\d+)*|\d+(?:\.\d+)*"
APPENDIX_REF = re.compile(
    rf"(?<!\w)(?P<word>appendix|appendices)\s*(?P<first>{_APPENDIX_NUMBER})"
    rf"(?P<rest>(?:{_JOIN}(?:{_APPENDIX_NUMBER}))*)(?![\w.]?\w)",
    re.IGNORECASE,
)
_APPENDIX_NUMBER_RE = re.compile(_APPENDIX_NUMBER)
# "(3)" alone, not right after a letter, digit or bracket ("f(3)", "x_(3)" are maths).
BARE_EQUATION_REF = re.compile(r"(?<![\w)\]\u27e7])\((?P<num>\d+(?:\.\d+)*[a-z]?)\)(?!\w)")
# A bare "(3)" is a reference only right after a word that introduces an equation
# ("from (3)", "using (1)", "substituting (2) into (4)", "by (5)"), or joined to such a
# reference ("using (1) and (2)"). Procedure steps, parts of a question and enumerations
# print "(2)" too ("Repeat steps (2) and (3)", "Answer question (3)", "three parts: (1)
# measure ..."), and a link from them would jump to the wrong place.
_BARE_CUE = re.compile(
    r"\b(?:from|using|use|into|by|in|with|via|substituting|substitute|combining|combine|"
    r"comparing|compare|eliminating|eliminate|applying|apply|rearranging|rearrange|"
    r"solving|solve|differentiating|differentiate|integrating|integrate|adding|add|"
    r"subtracting|subtract|multiplying|multiply|dividing|divide|equating|equate|see)\s*$",
    re.IGNORECASE,
)
_LONGEST_CUE = len("differentiating")
_BARE_JOIN = re.compile(r"\s*(?:,|and|or|&|to|from|into|with|by|,\s*and|,\s*or)\s*", re.IGNORECASE)
# A caption's own number ("Figure 2.3", "Fig. 4:", "Table 1.") at the start of a caption.
_CAPTION_NUMBER = {
    "figure": re.compile(r"^\s*(?:figure|fig\.?)\s*(\d+(?:[.\-]\d+)*[a-z]?)\b", re.IGNORECASE),
    "table": re.compile(r"^\s*table\s*(\d+(?:[.\-]\d+)*[a-z]?)\b", re.IGNORECASE),
}
_LABEL_NUMBER = re.compile(r"(\()?\s*(\d+(?:[.\-]\d+)*[a-z]?)\s*(\))?")
# A paragraph that starts like a caption ("Figure 2: ...", "Table 1. ..."): its number is
# the caption's own, not a reference.
_CAPTION_START = re.compile(r"\s*[.:|\u2013\u2014]")


TargetKind = Literal[
    "figure",
    "table",
    "equation",
    "section",
    "chapter",
    "appendix",
    "theorem",
    "lemma",
    "proposition",
    "corollary",
    "definition",
    "example",
]
_TARGET_KINDS: tuple[TargetKind, ...] = get_args(TargetKind)
# The first letters of a reference word -> its kind ("Fig.", "Figures" -> figure); a word
# that matches none of these is an equation ("Eq.", "Eqns").
_KIND_OF_PREFIX: tuple[tuple[str, TargetKind], ...] = (
    ("fig", "figure"),
    ("tab", "table"),
    ("sec", "section"),
    ("\u00a7", "section"),
    ("ch", "chapter"),
    ("app", "appendix"),
    ("th", "theorem"),
    ("lem", "lemma"),
    ("prop", "proposition"),
    ("cor", "corollary"),
    ("def", "definition"),
    ("ex", "example"),
)


def _key(number: str) -> str:
    """ "(2-3)" -> "2.3": one key for a number however it is bracketed or separated."""
    return number.strip().strip("()").strip().replace("-", ".").lower()


def _word_kind(word: str) -> TargetKind:
    lowered = word.lower()
    for prefix, kind in _KIND_OF_PREFIX:
        if lowered.startswith(prefix):
            return kind
    return "equation"


# What a numbered thing in running text is called where it is defined: a paragraph or
# heading that starts "Theorem 2.1." / "Definition 3 (Group)" / "Example 4:". The number must
# be followed by the label's own punctuation (or end the line): "Theorem 2.1 shows that" is a
# reference, not the theorem.
_LABELLED = re.compile(
    r"\s*(?P<word>theorem|lemma|proposition|corollary|definition|example)\s+"
    r"(?P<num>\d+(?:[.\-]\d+)*[a-z]?)\s*(?=[.:(\u2013\u2014]|$)",
    re.IGNORECASE,
)


@dataclass
class _Targets:
    """Number key -> element ids, per kind of target; and the equation numbers printed
    in brackets (only those make a bare "(3)" a reference)."""

    ids: dict[str, defaultdict[str, set[str]]] = field(
        default_factory=lambda: {k: defaultdict(set) for k in _TARGET_KINDS}
    )
    bracketed: set[str] = field(default_factory=set)

    def unique(self, kind: str, number: str) -> str | None:
        found = self.ids[kind].get(_key(number), set())
        return next(iter(found)) if len(found) == 1 else None

    def named(self, ref: Reference) -> str | None:
        """The one thing `ref` names; a bare "(3)" names only an equation numbered that way."""
        if ref.bare and _key(ref.number) not in self.bracketed:
            return None
        return self.unique(ref.kind, ref.number)


def crossref_targets(elements: Iterable[Element]) -> _Targets:
    """The figures, tables, equations, sections, ... that references can name, by number. What
    LaTeX printed in front of an element's own text (`Element.printed`) is read as a part of it,
    as it is in the text of a PDF."""
    targets = _Targets()
    for element in elements:
        lead = element.printed or ""
        caption = element.caption or (element.table.caption if element.table else None) or ""
        if element.kind in (Kind.FIGURE, Kind.TABLE) and lead + caption:
            for kind, pattern in _CAPTION_NUMBER.items():
                if match := pattern.match(lead + caption):
                    targets.ids[kind][_key(match.group(1))].add(element.id)
        elif element.kind is Kind.EQUATION and element.display != "inline":
            for match in _LABEL_NUMBER.finditer(element.equation_label or ""):
                key = _key(match.group(2))
                targets.ids["equation"][key].add(element.id)
                if match.group(1) and match.group(3):
                    targets.bracketed.add(key)
        elif element.kind in LINK_KINDS and element.text:
            _label_targets(element, targets)
    return targets


def _label_targets(element: Element, targets: _Targets) -> None:
    """The section, chapter, appendix, theorem, ... that this heading or paragraph is, by the
    number it starts with (`heading_number`: "3.2 Title", "Chapter 4", "Appendix A")."""
    text = (element.printed or "") + (element.text or "")
    if element.kind is Kind.HEADING and (read := heading_number(text)):
        label, number = read
        if label in ("", "section") and number[0].isdigit():
            targets.ids["section"][_key(number)].add(element.id)
        if label == "chapter" and number.isdigit():
            targets.ids["chapter"][_key(number)].add(element.id)
        if label == "appendix" or (not label and number[0].isalpha() and "." in number):
            targets.ids["appendix"][_key(number)].add(element.id)
    if match := _LABELLED.match(text):
        kind = _word_kind(match.group("word"))
        targets.ids[kind][_key(match.group("num"))].add(element.id)


@dataclass(frozen=True)
class Reference:
    """Text that refers to a figure, table or equation by number: "Figure 2.3" (the word
    and the first number), each further number of a list ("(4)" in "Eqs. (3) and (4)"),
    or a bare "(3)" (`bare`, a reference only when an equation prints that label)."""

    start: int
    end: int
    kind: TargetKind
    number: str
    bare: bool = False


def references(text: str) -> list[Reference]:
    """Every reference-shaped piece of `text`, in order (targets are not looked up)."""
    found: list[Reference] = []
    for pattern, numbers in ((CROSSREF, _NUMBER_RE), (APPENDIX_REF, _APPENDIX_NUMBER_RE)):
        for match in pattern.finditer(text):
            if match.start() == 0 and _CAPTION_START.match(text, match.end()):
                continue  # an unattached caption's own number
            kind = _word_kind(match.group("word"))
            found.append(Reference(match.start(), match.end("first"), kind, match.group("first")))
            offset = match.start("rest")
            for number in numbers.finditer(match.group("rest")):
                start, end = offset + number.start(), offset + number.end()
                found.append(Reference(start, end, kind, number.group()))
    taken = _places((r.start, r.end) for r in found)
    cued_end = -1  # end of the last bare reference an equation cue introduced
    for match in BARE_EQUATION_REF.finditer(text):
        start = before = match.start()
        while before and text[before - 1].isspace():
            before -= 1  # the end of the word before it
        if not before:
            continue  # "(1) Measure the speed": an enumeration label, not a reference
        joined = cued_end >= 0 and _BARE_JOIN.fullmatch(text, cued_end, start)
        if not (joined or _BARE_CUE.search(text, max(0, before - _LONGEST_CUE), start)):
            continue  # "Repeat steps (2) and (3)", "three parts: (1) ..., (2) ...": a list
        if taken.isdisjoint(range(start, match.end())):
            found.append(Reference(start, match.end(), "equation", match.group(), True))
            cued_end = match.end()
    return sorted(found, key=lambda r: r.start)


def widen_internal(text: str, links: list[Link]) -> list[Link]:
    """A PDF link on just the number of a reference ("Figure 1", hyperref links only the
    "1") is widened to the whole reference, so the link text says what it points at. The
    PDF's own target is kept; a reference holding more than one link is left alone."""
    out = list(links)
    by_place = _by_place((k.start, k.end) for k in out)
    for ref in references(text) if out else ():
        on_it = _touching(by_place, ref.start, ref.end)
        if len(on_it) != 1:
            continue
        link = out[on_it[0]]
        if ref.start <= link.start and link.end <= ref.end and link.kind == "internal":
            out[on_it[0]] = link.model_copy(update={"start": ref.start, "end": ref.end})
            for at in (*range(ref.start, link.start), *range(link.end, ref.end)):
                by_place[at].append(on_it[0])
    return out


def to_the_number(
    text: str, links: list[Link], targets: _Targets, element_id: str | None = None
) -> list[Link]:
    """The PDF's links into the document (`links`), each on or around one reference by number
    ("Figure 4.32", or just its "4.32") pointed at the one thing with that number. The point a
    PDF gives only says where on a page to scroll to, so it decides (`target_at`) for the other
    links: those with no number in their words, two of them, or one that nothing or more than
    one thing has. A target that is the element itself (`element_id`) changes nothing."""
    found = references(text) if links else []
    by_place = _by_place((r.start, r.end) for r in found)
    out: list[Link] = []
    for link in links:
        named = _touching(by_place, link.start, link.end)
        target = targets.named(found[named[0]]) if len(named) == 1 else None
        if link.kind == "internal" and target not in (None, element_id):
            link = link.model_copy(update={"target_id": target})
        out.append(link)
    return out


def crossrefs(
    text: str, targets: _Targets, taken: Sequence[Link] = (), element_id: str | None = None
) -> list[Link]:
    """Cross-reference links in one element's text, never overlapping `taken` links or
    inline markers, and none where the number names no target or more than one, or where the
    target is the element itself (`element_id`: "Theorem 2.1 (Rolle)." at the start of
    theorem 2.1)."""
    named = references(text)
    if not named:
        return []
    covered = _places([*((k.start, k.end) for k in taken), *_marker_ranges(text)])
    found: list[Link] = []
    for ref in named:
        target = targets.named(ref)
        if target is None or target == element_id:
            continue
        if not covered.isdisjoint(range(ref.start, ref.end)):
            continue
        found.append(Link(start=ref.start, end=ref.end, kind="crossref", target_id=target))
        covered.update(range(ref.start, ref.end))
    return found


# ============================================================================ colour


def body_colour(glyphs: Iterable[Glyph]) -> tuple[int, int, int] | None:
    """The colour most of the text is printed in, when it is dark enough to read as body
    text (else None: light body text counts as coloured)."""
    counts = Counter(g.rgb for g in glyphs)
    if not counts:
        return None
    rgb = counts.most_common(1)[0][0]
    ok = contrast.contrast_ratio(rgb, contrast.OUTPUT_BACKGROUND) >= contrast.MIN_TEXT_CONTRAST
    return rgb if ok else None


def _pieces_outside(
    runs: list[tuple[int, int, tuple[int, int, int]]], links: Sequence[Link], text: str
) -> int:
    """How many pieces of the runs are left without the linked text (a link is written in
    the link colour); a piece counts only when it has a letter or digit."""
    count = 0
    for start, end, _ in runs:
        pieces = [(start, end)]
        for link in links:
            pieces = [
                part
                for s, e in pieces
                for part in ((s, min(e, link.start)), (max(s, link.end), e))
                if part[0] < part[1]
            ]
        for s, e in pieces:
            piece = text[s:e]
            count += bool(INLINE_MARKER_RE.search(piece) or any(c.isalnum() for c in piece))
    return count


def colour_runs(
    element: Element, aligner: _Aligner, body: tuple[int, int, int] | None, links: Sequence[Link]
) -> int:
    """How many coloured passages the element has, links left out."""
    candidates = aligner.glyphs_in(element)
    if not any(contrast.is_run_colour(g.rgb, body) for g in candidates):
        return 0
    glyphs, alignment = aligner.of(element)
    runs = labelled_runs(
        element.text or "",
        alignment,
        lambda i: glyphs[i].rgb if contrast.is_run_colour(glyphs[i].rgb, body) else None,
        across_markers=True,
    )
    return _pieces_outside(runs, links, element.text or "")


# A style that covers this share of an element's characters or more is the block's own style
# (a paragraph set in italic, a bold caption), not emphasis inside it.
STYLE_SHARE = 0.7
# The glyph trait of each style run kind, in the order the runs are listed.
STYLE_TRAITS = (("strong", "bold"), ("emphasis", "italic"), ("code", "mono"))


def style_runs(element: Element, aligner: _Aligner) -> list[Run]:
    """The element's bold, italic and fixed-pitch words as runs (`strong`, `emphasis`,
    `code`; offsets into its text), from the weight, slant and pitch of the characters printed
    there (`Glyph`). A style that covers `STYLE_SHARE` of the element's placed characters is
    the block's own and makes no run, a run never contains an inline-equation marker (the
    equation owns the letters it took as variables) and one italic letter is not a run (a
    variable the equation path left in the text), and a run is kept only when it has a letter
    or a digit. A PDF with no italic face has no italic glyph, so it has no italic runs.
    A code block and a glossary entry (written as a term and a definition) get none, and nor
    does an element read from the page picture: its reader marked the words it saw set apart."""
    text = element.text or ""
    if element.preformatted or element.term_end is not None or not text:
        return []
    if IMAGE_PAGE_REASON in element.reasons:
        return []
    candidates = aligner.glyphs_in(element)
    if not any(g.bold or g.italic or g.mono for g in candidates):
        return []
    glyphs, alignment = aligner.of(element)
    placed = [i for i in alignment if i is not None]
    found: list[Run] = []
    for kind, trait in STYLE_TRAITS:
        if not (count := sum(getattr(glyphs[i], trait) for i in placed)):
            continue
        if count >= STYLE_SHARE * len(placed):
            continue
        spans = labelled_runs(
            text,
            alignment,
            lambda i, trait=trait: True if getattr(glyphs[i], trait) else None,
            across_markers=False,
        )
        for start, end, _ in spans:
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            piece = text[start:end]
            if not any(c.isalnum() for c in piece):
                continue
            if kind == "emphasis" and len(piece) == 1:
                continue  # one italic letter is a variable the equation path left in the text
            found.append(Run(start=start, end=end, kind=kind))
    return sorted(found, key=lambda r: (r.start, r.end))


def bold_marker(element: Element, aligner: _Aligner) -> bool:
    """Is the printed marker of this list item ("(b)", "2.") set in bold while the item's words
    are not? The marker is not in `text`, so `style_runs` never sees it: its glyphs are the ones
    in the item's box that no word of the text took. Bold under the same rule as a run: its
    letters and digits are all bold, and the item as a whole (marker and words) is not bold
    enough to be the block's own style (`STYLE_SHARE`). A bullet has no letters: never bold."""
    marker = element.list_marker or ""
    if element.kind is not Kind.LIST_ITEM or not element.text:
        return False
    if not any(c.isalnum() for c in marker):
        return False
    glyphs, alignment = aligner.of(element)
    placed = [i for i in alignment if i is not None]
    taken = set(placed)
    spare = [i for i in range(len(glyphs)) if i not in taken]
    mine = [spare[k] for k in align(marker, [glyphs[i] for i in spare]) if k is not None]
    letters = [i for i in mine if glyphs[i].c.isalnum()]
    if not letters or not all(glyphs[i].bold for i in letters):
        return False
    return sum(glyphs[i].bold for i in (*placed, *mine)) < STYLE_SHARE * (len(placed) + len(mine))


# A filled rectangle behind text is a highlight when it hugs one line: no taller than this many
# times the size of the glyphs it holds (a padded box, a shaded callout, a table's shaded
# cell, a theorem's frame are taller or wider than their words need) and no shorter than this
# share of it. Its colour is a real colour of its own: lighter than `HIGHLIGHT_MIN_LIGHTNESS`
# is dark paint (a bar, reversed text), near white or a grey is the page's or a box's shade.
HIGHLIGHT_MAX_HEIGHT = 1.5
HIGHLIGHT_MIN_HEIGHT = 0.6
HIGHLIGHT_MIN_LIGHTNESS = 0.5


def is_highlight_colour(rgb: tuple[int, int, int]) -> bool:
    """Is a fill in this colour the colour of a highlight (see `HIGHLIGHT_MIN_LIGHTNESS`)?"""
    lightness, chroma, _ = contrast.oklch(rgb)
    return (
        HIGHLIGHT_MIN_LIGHTNESS <= lightness < contrast.WHITEISH_LIGHTNESS
        and chroma >= contrast.GREY_CHROMA
    )


# Filled rectangles of one color and height that stand side by side in a row of this many or
# more are shading (a table's header row, a heat map, a bar), not a highlight of words.
HIGHLIGHT_ROW = 3


def highlight_marks(marks: Sequence[Highlight]) -> list[Highlight]:
    """`marks` without the filled rectangles that are shading: those of the same color, top and
    bottom (to the point) that make a row of `HIGHLIGHT_ROW` or more on the page. A highlight
    annotation is always kept."""
    rows = Counter((m.rgb, round(m.bbox[1]), round(m.bbox[3])) for m in marks if m.rgb is not None)
    return [
        m
        for m in marks
        if m.rgb is None or rows[(m.rgb, round(m.bbox[1]), round(m.bbox[3]))] < HIGHLIGHT_ROW
    ]


def highlighted_glyphs(glyphs: Sequence[Glyph], marks: Iterable[Highlight]) -> set[int]:
    """Indexes into `glyphs` of the glyphs highlighted: every glyph whose middle is inside a
    Highlight annotation's quad, or inside a filled rectangle that has the colour of a
    highlight (`is_highlight_colour`) and the height of one line of the glyphs it holds
    (`HIGHLIGHT_MAX_HEIGHT`)."""
    marked: set[int] = set()
    lit = [m for m in marks if m.rgb is None or is_highlight_colour(m.rgb)]
    if not lit:
        return marked
    index = _ByHeight(glyphs)
    for mark in lit:
        inside = index.inside(mark.bbox)
        if mark.rgb is not None and inside:
            size = sorted(glyphs[i].size for i in inside)[len(inside) // 2]
            height = mark.bbox[3] - mark.bbox[1]
            if not HIGHLIGHT_MIN_HEIGHT * size <= height <= HIGHLIGHT_MAX_HEIGHT * size:
                continue
        marked.update(inside)
    return marked


def highlight_runs(element: Element, aligner: _Aligner, marks: Sequence[Highlight]) -> list[Run]:
    """The element's highlighted words as runs of kind `highlight` (offsets into its text),
    from the highlight marks of its page: each run trimmed of spaces and kept only when it has
    a letter or a digit, and never across an inline-equation marker. A code block and a
    glossary entry get none, as with `style_runs`."""
    text = element.text or ""
    if element.preformatted or element.term_end is not None or not text:
        return []
    near = [m for m in marks if _overlaps(m.bbox, element.bbox, BOX_SLACK)]
    if not near:
        return []
    glyphs, alignment = aligner.of(element)
    lit = highlighted_glyphs(glyphs, near)
    if not lit:
        return []
    found: list[Run] = []
    for start, end, _ in labelled_runs(
        text, alignment, lambda i: True if i in lit else None, across_markers=False
    ):
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if any(c.isalnum() for c in text[start:end]):
            found.append(Run(start=start, end=end, kind="highlight"))
    return found


# ============================================================================ comments


def _gap(a: BBox, b: BBox) -> float:
    """The distance between two boxes (0 when they touch or overlap)."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return (dx * dx + dy * dy) ** 0.5


def _overlap_area(a: BBox, b: BBox) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _anchor(body: Sequence[Element], mark: PdfMark, strikes: Sequence[Strike]) -> Element | None:
    """The element of the page the comment goes after: the one with the most of the
    annotation's box on it, else the one nearest to it. A caret that stands at the end of a
    struck-out passage goes after the element that holds the passage."""
    box = mark.box
    if mark.kind == "Caret":
        near = [(_gap(box, k.bbox), k.bbox) for k in strikes if k.annotation]
        reach = [(gap, bbox) for gap, bbox in near if gap <= CARET_REACH]
        if reach:
            box = min(reach)[1]
    if not body:
        return None

    def distance(e: Element) -> tuple[bool, float, float, float, int]:
        # On an element: the one with most of the box on it. Beside the text, in a margin:
        # the one at the same height, nearest across, as the page reads.
        away = max(box[1] - e.bbox[3], e.bbox[1] - box[3], 0.0)
        across = max(box[0] - e.bbox[2], e.bbox[0] - box[2], 0.0)
        return (_gap(box, e.bbox) > 0, -_overlap_area(box, e.bbox), away, across, e.order)

    return min(body, key=distance)


def _in_reading_order(marks: Sequence[PdfMark]) -> list[PdfMark]:
    """The page's comments from top to bottom, each followed by its replies (/IRT) in the
    file's order; a reply whose parent has no comment of its own stands at its own place."""
    known = {m.xref for m in marks}
    replies: dict[int, list[PdfMark]] = defaultdict(list)
    for m in marks:
        if m.parent in known and m.parent != m.xref:
            replies[m.parent].append(m)
    out: list[PdfMark] = []
    seen: set[int] = set()

    def visit(m: PdfMark) -> None:
        if m.xref in seen:
            return
        seen.add(m.xref)
        out.append(m)
        for reply in replies.get(m.xref, ()):
            visit(reply)

    for m in sorted(marks, key=lambda m: (m.box[1], m.box[0])):
        if m.parent not in known or m.parent == m.xref:
            visit(m)
    for m in marks:  # replies in a loop of replies: nobody is their parent, so keep them
        visit(m)
    return out


def comment_notes(
    elements: list[Element],
    marks: Mapping[int, Sequence[PdfMark]],
    strikes: Mapping[int, Sequence[Strike]],
) -> tuple[list[Element], int]:
    """`elements` with one paragraph for each comment of the PDF's annotations, after the
    element whose text the annotation covers (or is nearest to), and how many were made.

    The paragraph starts "Note on the page: "; a caret the file calls a replacement says
    "replace with" and then the text. A page with no element of its own has its notes after
    the last element before it. Nothing before them is renamed: an id is one past the highest
    on its page, and only `order` is renumbered. Layout keeps no notes field yet, so the
    comment is a paragraph and can be taken out like any other line."""
    if not marks:
        return elements, 0
    after: dict[str | None, list[Element]] = defaultdict(list)
    index: dict[int, int] = {}
    for e in elements:
        tail = e.id.rsplit("-e", 1)[-1]
        index[e.page] = max(index.get(e.page, -1), int(tail) if tail.isdecimal() else -1)
    count = 0
    for page, found in sorted(marks.items()):
        body = [e for e in elements if e.page == page and e.display != "inline"]
        placed: dict[int, Element | None] = {}
        for mark in _in_reading_order(found):
            # A reply stands where its parent does (its own box is the parent's, more or less).
            owner = (
                placed[mark.parent]
                if mark.parent in placed
                else _anchor(body, mark, strikes.get(page, ()))
            )
            if owner is None:  # nothing of the page: after the last element before it
                before = [e for e in elements if e.page < page and e.display != "inline"]
                owner = before[-1] if before else None
            placed[mark.xref] = owner
            index[page] = index.get(page, -1) + 1
            words = f"replace with {mark.contents}" if mark.replaces else mark.contents
            after[owner.id if owner else None].append(
                Element(
                    id=f"p{page + 1}-e{index[page]}",
                    kind=Kind.PARAGRAPH,
                    page=page,
                    bbox=mark.box,
                    order=0,
                    text=NOTE_LEAD + words,
                    reasons=[REASON_NOTE],
                )
            )
            count += 1
    if not count:
        return elements, 0
    # A note goes after the inline equations that follow its paragraph, not between them.
    tails: dict[str, str] = {}
    for e in elements:
        if e.id in after and e.display != "inline":
            tails[e.id] = e.id
    last: str | None = None
    for e in elements:
        if e.display == "inline" and e.parent_id in tails and tails[e.parent_id] == last:
            tails[e.parent_id] = e.id
        last = e.id
    moved: dict[str, list[Element]] = defaultdict(list)
    for owner_id, notes in after.items():
        if owner_id is not None:
            moved[tails[owner_id]].extend(notes)
    out: list[Element] = list(after.get(None, ()))
    for e in elements:
        out.append(e)
        out.extend(moved.get(e.id, ()))
    return [
        e if e.order == i else e.model_copy(update={"order": i}) for i, e in enumerate(out)
    ], count


# ============================================================================ struck text


class _ByHeight:
    """Glyphs in the order of their height on the page, so that a mark is held only against
    those it can meet: a table with a border round each cell has thousands of marks, and as
    many glyphs."""

    def __init__(self, glyphs: Sequence[Glyph]) -> None:
        self._ink = [strike_rule.Ink(g.bbox, g.size) for g in glyphs]
        middles = [(g.bbox[1] + g.bbox[3]) / 2 for g in glyphs]
        self._order = sorted(range(len(glyphs)), key=middles.__getitem__)
        self._middles = [middles[i] for i in self._order]
        self._tallest = max((g.bbox[3] - g.bbox[1] for g in glyphs), default=0.0)

    def _between(self, top: float, foot: float) -> list[int]:
        """The glyphs whose middle is at a height from `top` to `foot`."""
        return self._order[
            bisect.bisect_left(self._middles, top) : bisect.bisect_right(self._middles, foot)
        ]

    def inside(self, box: BBox) -> list[int]:
        """The glyphs whose middle is in `box`."""
        return [i for i in self._between(box[1], box[3]) if _centre_in(self._ink[i].bbox, box, 0.0)]

    def struck(self, rule: BBox) -> list[int]:
        """The glyphs the drawn `rule` strikes. A glyph it touches, and one of that glyph's row,
        has its middle no further from the rule than the tallest glyph is high."""
        near = self._between(rule[1] - self._tallest, rule[3] + self._tallest)
        return [near[k] for k in strike_rule.struck(rule, [self._ink[i] for i in near])]

    def meets(self, box: BBox) -> bool:
        """`box` overlaps a glyph."""
        x0, y0, x1, y1 = box
        near = (self._ink[i].bbox for i in self._between(y0 - self._tallest, y1 + self._tallest))
        return any(g[0] < x1 and g[2] > x0 and g[1] < y1 and g[3] > y0 for g in near)


def struck_glyphs(glyphs: Sequence[Glyph], strikes: Iterable[Strike]) -> set[int]:
    """Indexes into `glyphs` of the glyphs struck through.

    A StrikeOut annotation strikes every glyph whose middle is inside it. A drawn line
    strikes what `strike_rule.struck` says it strikes: the glyphs of one row it
    crosses through the middle. An underline, a rule under blanks, an overline, a table rule
    between rows and a highlight behind text cross no glyph so, and strike nothing."""
    index = _ByHeight(glyphs)
    struck: set[int] = set()
    for strike in strikes:
        struck.update(index.inside(strike.bbox) if strike.annotation else index.struck(strike.bbox))
    return struck


# A drawn mark that strikes text must also show on the page: the share of its length, at this
# many pixels to the point, that a render finds inked. Clipped away, covered or in a layer
# that is off, a mark is in the page's drawings but not on the page (a vector figure's legend
# sample drawn outside its clip), and a reader who sees no line sees no deleted text.
STRIKE_SCALE = 8
STRIKE_DRAWN_SHARE = 0.9
STRIKE_INK_BELOW = 210  # of 255, grey: a hairline's antialiased row still counts


def drawn_strikes(
    page: pymupdf.Page, strikes: list[Strike], glyphs: Sequence[Glyph]
) -> list[Strike]:
    """`strikes` without the drawn marks that would strike text but that the page does not
    show. Only those marks are rendered (a thin strip along each): the others strike nothing,
    so whether they show does not matter. A render that fails keeps the mark. The caller holds
    `_LOCK`."""
    index = _ByHeight(glyphs)
    return [
        strike
        for strike in strikes
        if strike.annotation
        or not index.meets(strike.bbox)
        or not index.struck(strike.bbox)
        or _shows(page, strike.bbox)
    ]


def _shows(page: pymupdf.Page, box: BBox) -> bool:
    """A strip of the page along the drawn mark `box` is inked along its length (every
    column of the strip, bar the odd gap, holds a pixel darker than paper)."""
    x0, y0, x1, y1 = box
    try:
        strip = pymupdf.Rect(x0, y0 - 0.1, x1, y1 + 0.1) & page.rect
        if strip.is_empty:
            return True
        pix = glyph_boxes.draw(
            page,
            matrix=pymupdf.Matrix(STRIKE_SCALE, STRIKE_SCALE),
            clip=strip,
            colorspace=pymupdf.csGRAY,
            alpha=False,
        )
    except Exception:  # an unreadable render is not evidence the mark is hidden
        return True
    rows, width, data = pix.height, pix.width, pix.samples
    inked = sum(
        any(data[r * width + c] < STRIKE_INK_BELOW for r in range(rows)) for c in range(width)
    )
    return inked >= STRIKE_DRAWN_SHARE * width


def token_runs(element: Element, fields: Sequence[FormField] = ()) -> list[Run]:
    """The element's blanks and printed checkboxes as runs (SW36), found in its text. The
    drawn blanks and the empty fields are in the text already, as underscores, and a field's
    box as a ballot box. No flag and no glyphs: what the text says is what the runs mark, so
    a reviewer's retyped text gets the same. The value of a filled field (`fields`, SW39) is
    a blank too: the first place in the element, under the field, where its text stands."""
    text = element.text or ""
    if not text or any(r.kind in ("blank", "checkbox") for r in element.runs):
        return []
    found = inline_text.token_runs_in(text)  # the one rule, as words with no element get it
    for f in fields:
        if not f.value or not _overlaps(f.box, element.bbox, BOX_SLACK):
            continue
        at = text.find(f.value)
        while at >= 0 and any(r.start < at + len(f.value) and at < r.end for r in found):
            at = text.find(f.value, at + 1)
        if at >= 0:
            found.append(Run(start=at, end=at + len(f.value), kind="blank"))
    return sorted(found, key=lambda r: (r.start, r.end))


def deleted_runs(
    element: Element,
    aligner: _Aligner,
    strikes: Sequence[Strike],
    equations: Mapping[str, Element] | None = None,
) -> list[Run]:
    """The element's struck runs (offsets into its text): its struck glyphs mapped onto the
    text, each run trimmed of spaces and kept only when it has a letter, a digit or an
    inline equation. An inline equation (`equations`, by id) is struck when most of its glyphs
    are; it has no glyph in the text, so it is a run of its own, joined to a struck run
    beside it with only spaces between."""
    box = element.bbox
    near = [s for s in strikes if _overlaps(s.bbox, box, BOX_SLACK)]
    if not near:
        return []
    glyphs, alignment = aligner.of(element)
    struck = struck_glyphs(glyphs, near)
    if not struck:
        return []
    text = element.text or ""
    runs = [
        (start, end)
        for start, end, _ in labelled_runs(
            text, alignment, lambda i: True if i in struck else None, across_markers=True
        )
        if INLINE_MARKER_RE.search(text[start:end]) or any(c.isalnum() for c in text[start:end])
    ]
    for match in INLINE_MARKER_RE.finditer(text):
        equation = (equations or {}).get(match.group(1))
        if equation is None:
            continue
        inside = [i for i, g in enumerate(glyphs) if _centre_in(g.bbox, equation.bbox, 0.0)]
        if inside and sum(i in struck for i in inside) * 2 > len(inside):
            runs.append((match.start(), match.end()))
    merged: list[list[int]] = []
    for start, end in sorted(runs):
        if merged and not text[merged[-1][1] : start].strip():
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [
        Run(start=start, end=end, kind="deleted")
        for start, end in merged
        if _marks_words(text, start, end)
    ]


def _struck_cell_words(element: Element, glyphs: Sequence[Glyph], near: Sequence[Strike]) -> bool:
    """A table has struck words when a mark as short as a cell (an annotation, or a drawn rule
    under 60% of the table's width: a border that runs into small glyphs is no strike) crosses
    `STRUCK_CELL_CHARS` letters or digits of the table's own size (a raised mark or a
    subscript is smaller)."""
    width = element.bbox[2] - element.bbox[0]
    marks = [s for s in near if s.annotation or s.bbox[2] - s.bbox[0] < STRUCK_RULE_SHARE * width]
    sizes = sorted(g.size for g in glyphs if g.size)
    if not marks or not sizes:
        return False
    full = sizes[len(sizes) // 2] * STRUCK_SIZE_SHARE
    struck = struck_glyphs(glyphs, marks)
    return (
        sum(glyphs[i].c.isalnum() and glyphs[i].size >= full for i in struck) >= STRUCK_CELL_CHARS
    )


def struck_not_kept(
    elements: Sequence[Element], aligner: _Aligner, strikes: Mapping[int, Sequence[Strike]]
) -> list[Notice]:
    """`struck_not_kept` for each table and each display equation the page strikes through.

    Neither carries runs (a table's cells and an equation read by a model have no offsets
    into glyphs), so the strike would be lost without a word. An equation a paragraph holds
    as an inline marker is not one: its strike is a run of that paragraph (`deleted_runs`).
    The same bar-like marks that strike words (a fraction bar, a line over a symbol) also
    cross the glyphs of equations, so an equation counts as struck only when most of its
    glyphs are (as for an inline equation); a table when a short mark crosses words of its own
    size (`_struck_cell_words`).
    """
    inline = {m.group(1) for e in elements for m in INLINE_MARKER_RE.finditer(e.text or "")}
    out: list[Notice] = []
    for element in elements:
        if element.kind not in (Kind.TABLE, Kind.EQUATION) or element.id in inline:
            continue
        near = [
            s for s in strikes.get(element.page, ()) if _overlaps(s.bbox, element.bbox, BOX_SLACK)
        ]
        if not near:
            continue
        glyphs = aligner.glyphs_in(element)
        if element.kind is Kind.EQUATION:
            struck = struck_glyphs(glyphs, near)
            kept = bool(struck) and len(struck) * 2 > len(glyphs)
        else:
            kept = _struck_cell_words(element, glyphs, near)
        if kept:
            out.append(make("struck_not_kept", page=element.page, element_id=element.id))
    return out


# ============================================================================ language


def _document_language(
    elements: Sequence[Element],
    pdf_lang: str | None,
    layout_lang: str,
    chosen: str | None = None,
) -> tuple[str, LangSource, list[Notice]]:
    """The document language, from the first of these that has one (SW20d): what the person
    chose at upload (stated, so no notice); the text, by script and then the detector
    (`language.document_language`; the file's own /Lang says the tag when it agrees, and
    otherwise loses: Word writes en-US into files in other languages); the file's own /Lang
    when the text is too short to say and is in its script; else English, assumed. A text in
    no one language (`lang_mixed`) and an assumed one (`lang_assumed`) are checks the
    instructor answers on the job page (SW20a). Passages the page reader saw to be in another
    language than their page's do not count, unless too little text is left without them."""
    if chosen and (tag := language.document_tag(chosen)):
        return tag, "user", []
    stated = pdf_lang
    if not stated and layout_lang and layout_lang != language.DEFAULT_LANG:
        # Layout only reports a language other than the default from the PDF's /Lang.
        stated = language.document_tag(layout_lang)
    running = [e for e in elements if e.kind in (*RUNNING_KINDS, Kind.HEADING)]
    texts = [e.text or "" for e in running]
    try:
        own = [e.text or "" for e in running if not e.lang]
        found = language.document_language(own) or language.document_language(texts)
    except Exception as exc:  # the detector (its model file, NumPy) failing to load
        log.warning("language detection failed: %s", type(exc).__name__)
        return (
            stated or language.DEFAULT_LANG,
            "pdf" if stated else "default",
            ([] if stated else [make("lang_assumed")]),
        )
    mixed = [make("lang_mixed")] if found and found.mixed else []
    if found is not None:
        if stated and _agrees(stated, found.lang):
            return stated, "pdf", mixed  # the file says it, and the text agrees
        return found.lang, "detected", [make("lang_detected"), *mixed]
    if stated and language.fits_text(stated, texts):
        return stated, "pdf", []
    return language.DEFAULT_LANG, "default", [make("lang_assumed")]


def _agrees(stated: str, detected: str) -> bool:
    """The file's tag names the language the text is in. Han text without kana is Chinese
    to the detector and may be a Japanese file in kanji alone."""
    if language.primary(stated) == detected:
        return True
    return detected == "zh" and language.primary(stated) == "ja"


def passages(elements: Sequence[Element], document_lang: str) -> dict[str, str | None]:
    """Element id -> the passage's language when it differs from the document's, for
    every paragraph and list item (None where it does not). A detector that cannot run
    marks no passage; links, cross-references and colours do not depend on it."""
    try:
        return {
            e.id: language.passage_language(e.text or "", document_lang)
            for e in elements
            if e.kind in RUNNING_KINDS and e.text
        }
    except Exception as exc:
        log.warning("passage language detection failed: %s", type(exc).__name__)
        return {}


# ============================================================================ the pass


@dataclass
class TextPassResult:
    """The elements with links and passage languages; the document language and where it
    came from; the pass's notices; and the PDF's link annotations count."""

    elements: list[Element]
    lang: str
    lang_source: LangSource
    notices: list[Notice]
    annotations: int = 0
    # Coloured passages found (counted, not kept: the notice `colour_used` says so).
    colour_runs: int = 0
    # Struck runs found.
    deleted_runs: int = 0
    # Bold, italic, fixed-pitch and highlighted runs found, by kind, whether or not written.
    style_runs: dict[str, int] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        """Content-free numbers for the trace."""
        links = [k for e in self.elements for k in e.links]
        return {
            "links": sum(1 for k in links if k.kind in ("uri", "internal")),
            "typed_links": sum(1 for k in links if k.kind == "typed"),
            "crossrefs": sum(1 for k in links if k.kind == "crossref"),
            "colour_runs": self.colour_runs,
            "deleted_runs": self.deleted_runs,
            "deleted_runs_written": sum(r.kind == "deleted" for e in self.elements for r in e.runs),
            "strong_runs": self.style_runs.get("strong", 0),
            "emphasis_runs": self.style_runs.get("emphasis", 0),
            "code_runs": self.style_runs.get("code", 0),
            "highlight_runs": self.style_runs.get("highlight", 0),
            "blanks": sum(r.kind == "blank" for e in self.elements for r in e.runs),
            "checkboxes": sum(r.kind == "checkbox" for e in self.elements for r in e.runs),
            "passages": sum(1 for e in self.elements if e.lang),
            "notices": len(self.notices),
        }


def _wraps(element: Element, aligner: _Aligner) -> Callable[[int], bool]:
    """For `typed_addresses`: is the character before offset `at` of the element's text the
    last of a printed line, with more of the text on a later line? Not at a line end the page
    keeps (a "break" run: an address block, a list of links), where each line is whole; and
    not where the glyphs of either side were not placed (nothing is known there)."""
    text = element.text or ""

    def wraps(at: int) -> bool:
        after = next((i for i in range(at, len(text)) if not text[i].isspace()), None)
        if not at or after is None:
            return False
        if any(r.kind == "break" and r.start < after and at < r.end for r in element.runs):
            return False
        glyphs, alignment = aligner.of(element)
        last, first = alignment[at - 1], alignment[after]
        if last is None or first is None:
            return False
        top, bottom = glyphs[last].bbox[1], glyphs[last].bbox[3]
        return not top <= (glyphs[first].bbox[1] + glyphs[first].bbox[3]) / 2 <= bottom

    return wraps


def _guessed_links(
    element: Element,
    own: list[Link],
    targets: _Targets,
    wraps: Callable[[int], bool] | None = None,
) -> list[Link]:
    """`own`, the links the file (or layout) gave `element`, with the addresses typed in its
    text with no link, then the references by number, added. The file's links keep their
    words, and nothing is linked inside maths. `wraps`: see `typed_addresses`."""
    text = element.text or ""
    links = sorted([*own, *typed_addresses(text, own, wraps)], key=lambda k: k.start)
    if element.kind in RUNNING_KINDS:
        links = sorted(
            [*links, *crossrefs(text, targets, links, element.id)], key=lambda k: k.start
        )
    return links


def source_links(elements: list[Element]) -> list[Element]:
    """The elements of a source document (Word, LaTeX: `source.convert`), or of parts of a PDF
    joined into one file (`combine.join`), with the same two
    kinds of link the PDF pass adds: typed addresses and references by number. Links the
    reader made from the file (web and email links) are kept, never overlapped; a source has
    no pages, glyphs or link annotations, so nothing else of the pass runs."""
    targets = crossref_targets(elements)
    out: list[Element] = []
    for element in elements:
        if element.kind not in LINK_KINDS or not element.text:
            out.append(element)
            continue
        own = list(element.links)
        if element.kind in RUNNING_KINDS:  # the number alone is linked: take in its word
            own = widen_internal(element.text, own)
        links = _guessed_links(element, own, targets)
        out.append(
            element.model_copy(update={"links": links}) if links != element.links else element
        )
    return out


def annotate(
    elements: list[Element],
    pdf: PdfText,
    *,
    pictured: Collection[int] = (),
    layout_lang: str = "en",
    chosen_lang: str | None = None,
) -> TextPassResult:
    """The pass on elements and what was read from the PDF (pure; see `apply`)."""
    aligner = _Aligner(pdf.glyphs)
    found = _Found()
    _pdf_links_onto(elements, pdf, aligner, found)
    targets = crossref_targets(elements)
    links: dict[str, list[Link]] = {}
    notices: list[Notice] = []
    unclear: Counter[tuple[int, str]] = Counter()
    for element in elements:
        if element.kind not in LINK_KINDS or not element.text:
            continue
        # Links layout made (a footnote's mark to the footnote) come first and win overlaps.
        laid = _tidy_links(element.text, found.links.get(element.id, []))
        laid = [k for k in laid if _marks_words(element.text, k.start, k.end)]
        laid = to_the_number(element.text, laid, targets, element.id)
        own = _tidy_links(element.text, [*element.links, *laid])
        if element.kind in RUNNING_KINDS:
            own = widen_internal(element.text, own)
        for link in own:
            if unclear_link(element.text, link.start, link.end):
                unclear[(element.page, element.id)] += 1
        # Neither is a link of the file, so neither is judged for its text above.
        own = _guessed_links(element, own, targets, _wraps(element, aligner))
        if own:
            links[element.id] = own
    body = body_colour(g for glyphs in pdf.glyphs.values() for g in glyphs)
    coloured = sum(
        colour_runs(element, aligner, body, links.get(element.id, []))
        for element in elements
        if element.kind in RUNNING_KINDS and element.text
    )
    struck: dict[str, list[Run]] = {}
    inline_equations = {e.id: e for e in elements if e.kind is Kind.EQUATION}
    for element in elements:
        strikes = pdf.strikes.get(element.page)
        if not strikes or element.kind not in LINK_KINDS or not element.text:
            continue
        stated = [s for s in strikes if s.annotation or element.page not in pictured]
        if found_struck := deleted_runs(element, aligner, stated, inline_equations):
            struck[element.id] = found_struck
        elif (
            len(stated) < len(strikes)
            and all(run.kind != "deleted" for run in element.runs)
            and deleted_runs(element, aligner, strikes, inline_equations)
        ):
            notices.append(make("struck_not_kept", page=element.page, element_id=element.id))
    styled: dict[str, list[Run]] = {}
    bold_markers: set[str] = set()
    marks = {page: highlight_marks(found_marks) for page, found_marks in pdf.highlights.items()}
    for element in elements:
        if element.kind not in RUNNING_KINDS or not element.text:
            continue
        own = [
            *style_runs(element, aligner),
            *highlight_runs(element, aligner, marks.get(element.page, ())),
        ]
        if own:
            styled[element.id] = sorted(own, key=lambda r: (r.start, r.end))
        if bold_marker(element, aligner):
            bold_markers.add(element.id)
    lang, source, lang_notices = _document_language(elements, pdf.lang, layout_lang, chosen_lang)
    langs = passages(elements, lang)
    updated = []
    for element in elements:
        update: dict[str, object] = {}
        if element.id in links:
            update["links"] = links[element.id]
        marked = [*struck.get(element.id, []), *styled.get(element.id, [])]
        if element.id in bold_markers:
            update["list_marker_bold"] = True
        if element.kind in LINK_KINDS:
            marked += token_runs(element, pdf.fields.get(element.page, ()))
        if marked:
            update["runs"] = sorted([*element.runs, *marked], key=lambda r: (r.start, r.end))
        if element.lang:  # (what the page reader saw: its word stands over the detector's)
            if language.same_language(element.lang, lang):
                update["lang"] = None
        elif langs.get(element.id):
            update["lang"] = langs[element.id]
        updated.append(element.model_copy(update=update) if update else element)
    updated, comments = comment_notes(updated, pdf.marks, pdf.strikes)  # after the language
    if comments:
        notices.append(make("annotations_read", count=comments))
    if pdf.attachment_count:
        notices.append(
            make(
                "attachments_not_converted",
                count=pdf.attachment_count,
                names=pdf.attachments[:MAX_ATTACHMENT_NAMES],
            )
        )
    for (page, owner), count in sorted(found.dropped.items(), key=lambda kv: str(kv[0])):
        notices.append(make("link_scheme_dropped", page=page, element_id=owner, count=count))
    for (page, owner), count in sorted(unclear.items()):
        notices.append(make("link_text_unclear", page=page, element_id=owner, count=count))
    if coloured:  # found, not kept: say so once, with how many passages
        notices.append(make("colour_used", count=coloured))
    notices.extend(notice_rules.from_runs(updated))
    notices.extend(struck_not_kept(updated, aligner, pdf.strikes))
    if form := sum(len(v) for v in pdf.fields.values()):
        notices.append(make("form_fields", count=form))
    notices.extend(lang_notices)
    found = sum(len(r) for r in struck.values())
    style_counts: Counter[str] = Counter(
        r.kind for found_styled in styled.values() for r in found_styled
    )
    return TextPassResult(
        updated,
        lang,
        source,
        notices,
        annotations=pdf.annotations,
        colour_runs=coloured,
        deleted_runs=found,
        style_runs=dict(style_counts),
    )


def apply(
    pdf_bytes: bytes,
    elements: list[Element],
    *,
    pages: Iterable[int],
    pictured: Collection[int] = (),
    layout_lang: str = "en",
    chosen_lang: str | None = None,
) -> TextPassResult:
    """The text pass for one conversion (the module docstring says what it adds).

    `pages` are the analysed pages (0-based). `pictured` are those a model read as a picture: it
    saw which lines strike words and which underline them, so on them a line drawn in the file
    marks no words as deleted. Where the model marked none either, a notice says to look (a
    StrikeOut annotation still marks them: the file says what it is). `layout_lang`
    is the language layout reported (`Layout.lang`: the PDF's /Lang, else "en"), `chosen_lang` the
    language the person chose at upload (`ConversionOptions.language`). Never raises: a PDF
    that cannot be read again gives no links or colours (the cross-references and the language
    still come from the text), and a failure of the pass itself leaves the elements as they
    were, with the language layout reported.
    """
    try:
        pdf = read_pdf(pdf_bytes, pages)
    except Exception as exc:  # a reading problem never fails the conversion
        log.warning("text pass could not read the PDF: %s", type(exc).__name__)
        pdf = PdfText()
    try:
        return annotate(
            elements,
            pdf,
            pictured=pictured,
            layout_lang=layout_lang,
            chosen_lang=chosen_lang,
        )
    except Exception as exc:
        log.warning("text pass failed: %s", type(exc).__name__)
        if chosen_lang and (tag := language.document_tag(chosen_lang)):
            return TextPassResult(list(elements), tag, "user", [])
        if pdf.lang or layout_lang != language.DEFAULT_LANG:
            return TextPassResult(list(elements), pdf.lang or layout_lang, "pdf", [])
        # Nothing says which language this is: assumed, and the job page asks.
        notices = [make("lang_assumed")]
        return TextPassResult(list(elements), language.DEFAULT_LANG, "default", notices)


# ============================================================================ language change


def set_document_language(result: DocumentResult, tag: str) -> DocumentResult:
    """The stored result with the document language the instructor chose on the job page.

    `tag` is a BCP 47 tag ("fr", "pt_br") or the English name of a language in
    `language.LANGUAGE_NAMES` ("French"); `lang` becomes its usual form ("fr", "pt-BR")
    and `lang_source` "user". The `lang_detected`, `lang_assumed` and `lang_mixed` notices go (the
    instructor has answered them), and the passage languages are worked out again
    against the new language, so a passage is marked only where it differs from it. A mark the
    detector does not make is the page reader's, and stands as in `annotate`. The detector's own
    are made again: Han letters alone are Chinese to it, and Japanese in a Japanese document.
    Raises ValueError for anything else, including tags that name no language ("und",
    "x-none"). Fixes are unchanged and so is the input result; the caller re-renders the
    HTML from the returned result (`web.review.rerender_html`) and stores both, as after
    a review decision (bumping `jobs.result_version` like one).
    """
    lang = language.document_tag(tag)
    if lang is None:
        raise ValueError("not a language tag")
    detected = passages([e for e in result.elements if e.lang], result.lang)
    langs = passages(result.elements, lang)
    for e in result.elements:
        if e.lang and e.lang != detected.get(e.id):
            langs[e.id] = None if language.same_language(e.lang, lang) else e.lang
    elements = [
        e.model_copy(update={"lang": langs.get(e.id)}) if e.id in langs or e.lang else e
        for e in result.elements
    ]
    answered = ("lang_detected", "lang_assumed", "lang_mixed")
    notices = [n for n in result.notices if n.code not in answered]
    return result.model_copy(
        update={"lang": lang, "lang_source": "user", "elements": elements, "notices": notices}
    )

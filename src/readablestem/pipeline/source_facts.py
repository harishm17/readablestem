"""Content-free facts about the input PDF, for the job page's before/after card.

`measure` reads the PDF once more after the steps have run (layout has already rendered
every analysed page in its crash probe, so reading them here is safe) and counts what a
screen-reader user gets from it: whether it is tagged, has a language and a title,
bookmarks, pictures (and, in a tagged PDF, pictures with alt text), links, and from the
elements the equations and tables layout found. Numbers and flags only
(`core.types.SourceFacts`): nothing here is document text, so the facts can be stored,
shown and counted like codes.

Two equation facts say what the text layer, the only thing a screen reader gets from an
untagged PDF, loses:

- `equations_flattened`: equations with 2-D structure (a fraction, a root, a power or
  other script, limits above and below, the rows and columns of a matrix or cases, a
  mark over a letter). The text layer is one line of characters, so all of that is
  gone ("v 2 over" for v squared). Structure is read from the converted MathML when
  there is one (`structure_parts`), else from layout's own evidence (a fraction bar or
  radical it drew, script-size characters). A script the text layer does keep, as a
  Unicode superscript or subscript character ("x²"), does not count.
- `bold_maths_letters`: letters in equations drawn in a bold font but stored as plain
  characters (TeX's bold d is the letter "d" in CMBX). The text layer drops the bold, so
  a vector reads as a scalar. A PDF that stores the styled letter itself (Chromium's
  U+1D41D) keeps it and is not counted.

Every fact degrades on its own: a PDF that cannot be opened, or a part of it that cannot
be read, leaves that fact at its default (`tagged=None`, counts from the elements only).
A detection problem never fails a conversion, and nothing from the PDF is logged.
"""

from __future__ import annotations

import contextlib
import logging
import re
from collections.abc import Iterable, Mapping
from xml.etree.ElementTree import Element as XmlElement

import defusedxml.ElementTree as SafeET
import pymupdf

from readablestem.core import structure_bound
from readablestem.core.page_checks import make
from readablestem.core.types import (
    KEPT_ORIGINAL_STATUSES,
    Element,
    Fix,
    Kind,
    Notice,
    SourceFacts,
)
from readablestem.pipeline import font_codes, layout, page_type, text_pass
from readablestem.pipeline.notices import (
    CUT_OFF,
    REPAIRED,
    STRUCTURE_IGNORED,
    STRUCTURE_UNREAD,
)

log = logging.getLogger(__name__)

# Structure codes, in the order the job page names them.
STRUCTURE_PARTS = (
    *("fraction", "root", "power", "superscript"),
    *("subscript", "limits", "rows", "accent"),
)
# Layout's evidence codes on an equation (`Element.reasons`) that mean 2-D structure.
_LAYOUT_STRUCTURE = {
    "fraction bar": "fraction",
    "radical sign": "root",
    "superscript": "superscript",
    "letter with sub/superscript": "subscript",
}
_SCRIPT_CODES = frozenset({"power", "superscript", "subscript"})
# Unicode super- and subscript characters: a script the text layer keeps ("x²").
_UNICODE_SCRIPTS = re.compile("[²³¹⁰-ₜ]")
_PRIMES = frozenset("′″‴'")
_MAX_MATHML_CHARS = 200_000
# Bold faces as layout recognises them: font flags bit 4, or the font's name.
_BOLD_FLAG = 16


# --------------------------------------------------------------------------- equations


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _token_text(node: XmlElement) -> str:
    return "".join(node.itertext()).strip()


_TOKENS = frozenset({"mi", "mn", "mo", "mtext", "ms"})
# A cell that starts with one of these continues the row before it ("= 250 m/s").
_RELATIONS = frozenset("=<>≤≥≠≈≡∝→⇒⇔\u223c")  # U+223C tilde operator


def _first_token(node: XmlElement) -> XmlElement | None:
    for child in node.iter():
        if _local(child.tag) in _TOKENS and _token_text(child):
            return child
    return None


def _aligned(table: XmlElement) -> bool:
    """A derivation set out in rows ("v = Δd/Δt", "= 250 m/s"): some cell starts with a
    relation. Its rows are lines of the text layer too, so they are not lost, unlike the
    rows and columns of a matrix or the cases of a definition."""
    for cell in table.iter():
        if _local(cell.tag) != "mtd":
            continue
        token = _first_token(cell)
        if token is not None and _local(token.tag) == "mo" and _token_text(token) in _RELATIONS:
            return True
    return False


def structure_parts(mathml: str) -> list[str]:
    """What 2-D structure this MathML has, as codes in `STRUCTURE_PARTS` order (each
    once): "fraction", "root", "power" (a number raised), "superscript" (anything else
    raised, primes excepted), "subscript", "limits" (above or below an operator),
    "rows" (a matrix or cases; not an aligned derivation, `_aligned`) and "accent" (a
    mark over a letter: a vector arrow, a hat). Empty for linear maths or MathML that
    does not parse."""
    if not mathml or len(mathml) > _MAX_MATHML_CHARS:
        return []
    try:
        root = SafeET.fromstring(mathml)
    except Exception:  # defusedxml raises several types; unparseable means unknown
        return []
    found: set[str] = set()
    for node in root.iter():
        name = _local(node.tag)
        children = list(node)
        if name == "mfrac":
            found.add("fraction")
        elif name in ("msqrt", "mroot"):
            found.add("root")
        elif name in ("msup", "msubsup") and len(children) >= 2:
            sup = children[-1]
            text = _token_text(sup)
            if text and all(ch in _PRIMES for ch in text):
                pass  # f′: a prime reads the same on one line
            elif _local(sup.tag) == "mn":
                found.add("power")
            else:
                found.add("superscript")
            if name == "msubsup":
                found.add("subscript")
        elif name == "msub":
            found.add("subscript")
        elif name in ("munder", "munderover"):
            found.add("limits")
        elif name == "mover":
            found.add("accent")
        elif name == "mtable" and not _aligned(node):
            found.add("rows")
    return [part for part in STRUCTURE_PARTS if part in found]


def _layout_parts(element: Element) -> list[str]:
    found = {_LAYOUT_STRUCTURE[r] for r in element.reasons if r in _LAYOUT_STRUCTURE}
    return [part for part in STRUCTURE_PARTS if part in found]


def flattened_parts(element: Element, fix: Fix | None) -> list[str]:
    """The structure of this equation that its text layer loses (codes as in
    `structure_parts`). From the converted MathML when the output uses it, else from
    layout's evidence. Scripts the text layer keeps as Unicode characters ("x²") are not
    lost."""
    equation = fix.equation if fix is not None else None
    used = fix is not None and fix.status not in KEPT_ORIGINAL_STATUSES
    parts = structure_parts(equation.mathml) if equation is not None and used else []
    if not parts:
        parts = _layout_parts(element)
    if _UNICODE_SCRIPTS.search(element.text or ""):
        parts = [p for p in parts if p not in _SCRIPT_CODES]
    return parts


# --------------------------------------------------------------------------- the PDF


def _key(doc, xref: int, key: str) -> tuple[str, str]:
    try:
        kind, value = doc.xref_get_key(xref, key)
    except Exception:
        return "null", ""
    return str(kind), str(value)


def _tagged(doc) -> bool:
    kind, value = _key(doc, doc.pdf_catalog(), "MarkInfo/Marked")
    return kind == "bool" and value.strip() == "true"


def _has_lang(doc) -> bool:
    kind, value = _key(doc, doc.pdf_catalog(), "Lang")
    return kind in ("string", "name") and bool(value.strip().lstrip("/"))


def _has_title(doc) -> bool:
    """A metadata title a reader can use: not empty, a file name or a tool's default
    (layout's own test, the one that decides the HTML's title)."""
    return layout._meaningful_title((doc.metadata or {}).get("title")) is not None


def _pictures(page) -> int:
    """Raster images drawn on the page at a readable size (layout's decoration limit)."""
    least = layout.MIN_IMAGE_PT
    return sum(
        1
        for info in page.get_image_info()
        if (box := info.get("bbox")) and box[2] - box[0] >= least and box[3] - box[1] >= least
    )


def _bold_letters(page) -> list[tuple[float, float]]:
    """Where a bold font draws a plain letter on the page, read once for all the page's
    equations: the centre (x, y) of each letter."""
    letters = []
    blocks = page.get_text(
        "rawdict", flags=pymupdf.TEXTFLAGS_RAWDICT | page_type.actualtext_flag(page)
    )["blocks"]
    # The codes of a symbol or TeX font read as what the font draws, as layout reads them:
    # Symbol's bold "a" is an alpha, not a plain letter the text layer lost the bold of.
    font_codes.remap(blocks)
    for block in blocks:
        for line in block.get("lines", ()):
            for span in line.get("spans", ()):
                if not _bold_span(span):
                    continue
                letters += [
                    ((x0 + x1) / 2, (y0 + y1) / 2)
                    for ch in span.get("chars", ())
                    if _plain_letter(ch)
                    for x0, y0, x1, y1 in (ch["bbox"],)
                ]
    return letters


def _bold_span(span) -> bool:
    font = str(span.get("font", "")).split("+", 1)[-1]
    return bool(int(span.get("flags", 0)) & _BOLD_FLAG) or bool(layout._BOLD_FONT.search(font))


def _plain_letter(ch) -> bool:
    return ch.get("c", "").isascii() and ch.get("c", "").isalpha()


def _bold_plain_letters(page, element: Element, letters: list[tuple[float, float]]) -> int:
    """Letters in the equation's box that a bold font draws but the text layer stores as
    plain characters. `letters`: `_bold_letters` of the page, so the page is read once for
    all its equations (a clipped read per equation extracted the page again each time: 25 of
    136 s on a 100-page maths document). A letter is in the box its centre is in."""
    rect = pymupdf.Rect(element.bbox)
    if page.rotation % 360:
        rect = rect * page.derotation_matrix  # element boxes are in the displayed frame
    return sum(1 for x, y in letters if rect.x0 <= x <= rect.x1 and rect.y0 <= y <= rect.y1)


def _from_pdf(
    pdf_bytes: bytes,
    pages: list[int],
    equations: list[Element],
    facts: SourceFacts,
    figures_with_alt: int | None,
) -> SourceFacts:
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        log.warning("source facts: the PDF could not be opened: %s", type(exc).__name__)
        return facts
    try:
        tagged = _tagged(doc)
        update: dict[str, object] = {
            "tagged": tagged,
            "has_lang": _has_lang(doc),
            "has_title": _has_title(doc),
        }
        with contextlib.suppress(Exception):
            update["bookmarks"] = len(doc.get_toc(simple=True))
        images = links = bold = 0
        by_page: dict[int, list[Element]] = {}
        for element in equations:
            by_page.setdefault(element.page, []).append(element)
        for number in pages:
            if not 0 <= number < doc.page_count:
                continue
            try:
                page = doc[number]
                page_type.turn_page(page)  # element boxes are in the turned frame
                images += _pictures(page)
                # Link annotations of any kind, counted as the text pass counts them.
                links += text_pass.link_count(doc, [number])
                if equations_here := by_page.get(number):
                    letters = _bold_letters(page)  # one read of the page for all of them
                    bold += sum(_bold_plain_letters(page, e, letters) for e in equations_here)
            except Exception as exc:  # one unreadable page leaves the others counted
                log.warning("source facts: a page could not be read: %s", type(exc).__name__)
        update |= {"images": images, "links": links, "bold_maths_letters": bold}
        if tagged and figures_with_alt is not None:
            update["images_with_alt"] = min(figures_with_alt, images)
        return facts.model_copy(update=update)
    except Exception as exc:
        log.warning("source facts: the PDF could not be read: %s", type(exc).__name__)
        return facts
    finally:
        doc.close()


def measure(
    pdf_bytes: bytes,
    *,
    pages: Iterable[int],
    elements: Iterable[Element],
    fixes: Iterable[Fix],
    figures_with_alt: int | None = None,
) -> SourceFacts:
    """The facts for the analysed `pages` (0-based) of this PDF, given what layout found
    (`elements`) and the steps proposed (`fixes`, the first per element). Never raises.
    `figures_with_alt` is the number of `Figure` elements with alt text on `pages`, as the
    caller read them (`tagged.read`: the structure tree is read once for a job, there); without
    it (None: the caller did not read them, or did not finish) a tagged file's `images_with_alt`
    is not given, and the job page says the count was not checked.

    PyMuPDF is not thread-safe: this holds layout's lock (when it has one), like every
    other PyMuPDF call in the pipeline, and quiets MuPDF's messages, which can quote the
    file.
    """
    elements = list(elements)
    first_fix: dict[str, Fix] = {}
    for fix in fixes:
        first_fix.setdefault(fix.element_id, fix)
    equations = [e for e in elements if e.kind is Kind.EQUATION]
    facts = SourceFacts(
        equations=len(equations),
        equations_flattened=sum(1 for e in equations if flattened_parts(e, first_fix.get(e.id))),
        tables=sum(1 for e in elements if e.kind is Kind.TABLE),
    )
    lock = getattr(layout, "_LOCK", None)
    with lock if lock is not None else contextlib.nullcontext():
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_display_warnings(False)
        try:
            return _from_pdf(pdf_bytes, sorted(set(pages)), equations, facts, figures_with_alt)
        finally:
            pymupdf.TOOLS.reset_mupdf_warnings()  # the warning store can quote the PDF


# --------------------------------------------------------------------------- repaired files


def _repair_state(pdf_bytes: bytes) -> tuple[bool, int] | None:
    """Whether MuPDF had to repair the file when it opened it, and its page count; None when
    it cannot be opened (layout opened it, so this is not expected). Holds layout's lock and
    quiets MuPDF's messages, like `measure`."""
    lock = getattr(layout, "_LOCK", None)
    with lock if lock is not None else contextlib.nullcontext():
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_display_warnings(False)
        try:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            try:
                pages = doc.page_count  # counting the pages is what repairs a lost page tree
                return bool(doc.is_repaired), pages
            finally:
                doc.close()
        except Exception as exc:
            log.warning("repair check: the PDF could not be opened: %s", type(exc).__name__)
            return None
        finally:
            pymupdf.TOOLS.reset_mupdf_warnings()  # the warning store can quote the PDF


def structure_notices(pdf_bytes: bytes) -> list[Notice]:
    """`structure_ignored` (optional, one for the document) for a PDF whose structure tree was
    dropped when it was uploaded because MuPDF's walk of it costs more than a conversion may
    spend, `structure_unread` where a page could not be read to count that
    (`pdf_probe.strip_structure` leaves `structure_bound.IGNORED_KEY` in the catalog, named for
    the reason; every part cut from the file keeps it). Holds layout's lock like `measure`. Never
    raises: a file it cannot judge says nothing."""
    lock = getattr(layout, "_LOCK", None)
    with lock if lock is not None else contextlib.nullcontext():
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_display_warnings(False)
        try:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            try:
                kind, value = doc.xref_get_key(doc.pdf_catalog(), structure_bound.IGNORED_KEY)
                said = {
                    structure_bound.COST: STRUCTURE_IGNORED,
                    structure_bound.UNREADABLE: STRUCTURE_UNREAD,
                }.get(value.lstrip("/") if kind == "name" else "")
                return [make(said)] if said else []
            finally:
                doc.close()
        except Exception as exc:
            log.warning("structure check: the PDF could not be read: %s", type(exc).__name__)
            return []
        finally:
            pymupdf.TOOLS.reset_mupdf_warnings()  # the warning store can quote the PDF


def repair_notices(
    pdf_bytes: bytes, page_types: Mapping[int, page_type.PageTypeResult]
) -> list[Notice]:
    """What a person must be told of a PDF that was repaired when it was opened (a download
    that did not finish, a damaged cross-reference table), from the pages `page_type` found
    empty (blank, nothing painted at all). A file that was not repaired raises nothing: a
    blank page in a healthy file is normal.

    - The file's last pages are empty and an earlier page has content: it looks cut off. One
      `file_cut_off` notice, required: `page` is the first empty page (0-based) and `count`
      how many there are, to the end of the file. The owner continues with the pages before
      them or uploads a fresh copy.
    - Otherwise a repaired file gets one `file_repaired` line, optional. That includes a file
      with empty pages in the middle: MuPDF reads the pages after them, so the file is not
      cut short, and a blank page there is as likely meant to be blank as one that lost its
      content, which nothing in the file can tell apart.

    Never raises: a file it cannot judge says nothing."""
    try:
        state = _repair_state(pdf_bytes)
        if state is None or not state[0] or not page_types:
            return []
        empty = {
            n for n, kind in page_types.items() if kind.kind == "blank" and "empty" in kind.reasons
        }
        last = state[1] - 1
        end = last
        while end in empty:
            end -= 1
        if end < last and any(n <= end and n not in empty for n in page_types):
            return [make(CUT_OFF, page=end + 1, count=last - end)]
        return [make(REPAIRED)]
    except Exception as exc:  # a bug here must not cost the user a finished conversion
        log.warning("repair check failed: %s", type(exc).__name__)
        return []

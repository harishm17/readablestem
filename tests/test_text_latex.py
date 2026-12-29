"""The text pass on real PDFs: a LaTeX document with hyperref links, cross-references, a
French quotation and coloured text (tests/fixtures/layout/latex/links_language_colour.tex,
compiled by Tectonic), and PDFs built here for rotated pages, named destinations and /Lang.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import pymupdf

from readablestem.core.types import DocumentResult, Element
from steps_support import converted

FIXTURE = Path(__file__).parent / "fixtures" / "layout" / "latex" / "links_language_colour.pdf"


@cache
def passed() -> DocumentResult:
    return converted(FIXTURE.read_bytes())


def element(result: DocumentResult, starts: str) -> Element:
    return next(e for e in result.elements if (e.text or "").startswith(starts))


def shown(e: Element) -> list[tuple[str, str, str | None]]:
    text = e.text or ""
    return [(k.kind, text[k.start : k.end], k.href or k.target_id) for k in e.links]


# --------------------------------------------------------------------------- the LaTeX fixture


def test_web_and_email_links_keep_their_text():
    # The offline reader gives each printed line back as a paragraph, so the address that breaks
    # over two lines is a link on each part.
    links = [link for e in passed().elements for link in shown(e) if link[0] == "uri"]
    archive = "https://example.org/physics/archive/2025/lecture-notes/week-01-kinematics.pdf"
    assert links == [
        ("uri", "course syllabus", "https://example.org/physics/syllabus"),
        ("uri", "the instructor by email", "mailto:instructor@example.edu"),
        ("uri", archive.removesuffix("1-kinematics.pdf"), archive),
        ("uri", "1-kinematics.pdf", archive),
        ("uri", "here", "https://example.org/physics/problems"),
    ]


def test_the_ftp_link_is_dropped_and_unclear_links_are_noted():
    result = passed()
    owner = element(result, "1-kinematics.pdf")
    notices = [(n.code, n.element_id, n.count, n.review) for n in result.notices]
    assert ("link_scheme_dropped", owner.id, 1, "optional") in notices
    # "here"; the bare URL is not counted: the sentence around it says what it is.
    assert ("link_text_unclear", owner.id, 1, "optional") in notices
    assert "old \ufb01le server" in (owner.text or "")


def test_the_french_quotation_is_marked_and_the_document_is_english():
    result = passed()
    assert (result.lang, result.lang_source) == ("en", "detected")
    assert element(result, "La vitesse moyenne").lang == "fr"
    assert [e.id for e in result.elements if e.lang] == [element(result, "La vitesse").id]
    assert ("lang_detected", None) in [(n.code, n.element_id) for n in result.notices]


def test_coloured_text_is_counted_not_kept():
    result = passed()
    # the red words and the light grey hint; the dark grey sentence reads as black
    assert [(n.code, n.count) for n in result.notices if n.code == "colour_used"] == [
        ("colour_used", 2)
    ]


# --------------------------------------------------------------------------- built PDFs


def built(rotation: int = 0, lang: str | None = None) -> bytes:
    """Two pages: a paragraph with a web link and two internal links (one explicit, one
    to a named destination), and a heading on page 2 that both point at."""
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=612, height=792)
    first, second = doc[0], doc[1]
    text = "Read the course notes or go to Section Two for the details of the motion."
    first.insert_text((72, 100), text, fontsize=11, fontname="helv")
    second.insert_text((72, 300), "Section Two", fontsize=16, fontname="hebo")
    second.insert_text((72, 330), "The body of the second section is here.", fontsize=11)

    def rect(part: str) -> pymupdf.Rect:
        return first.search_for(part)[0]

    first.insert_link({"kind": pymupdf.LINK_URI, "from": rect("course notes"),
                       "uri": "https://example.org/notes"})  # fmt: skip
    first.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect("Section Two"), "page": 1,
                       "to": pymupdf.Point(72, 284)})  # fmt: skip
    # A named destination, as hyperref writes them: PDF coordinates (y up).
    names = doc.get_new_xref()
    doc.update_object(names, f"<< /Names [(sec.2) [{second.xref} 0 R /XYZ 72 508 null]] >>")
    tree = doc.get_new_xref()
    doc.update_object(tree, f"<< /Dests {names} 0 R >>")
    doc.xref_set_key(doc.pdf_catalog(), "Names", f"{tree} 0 R")
    target = rect("the details")
    annot = doc.get_new_xref()
    y0, y1 = 792 - target.y1, 792 - target.y0
    doc.update_object(
        annot,
        f"<< /Type /Annot /Subtype /Link /Rect [{target.x0} {y0} {target.x1} {y1}] "
        "/Border [0 0 0] /A << /S /GoTo /D (sec.2) >> >>",
    )
    annots = doc.xref_get_key(first.xref, "Annots")[1].strip("[]")
    doc.xref_set_key(first.xref, "Annots", f"[{annots} {annot} 0 R]")
    if lang:
        doc.xref_set_key(doc.pdf_catalog(), "Lang", f"({lang})")
    if rotation:
        for page in doc:
            page.set_rotation(rotation)
    return doc.tobytes()


def test_the_pdfs_lang_is_used_and_not_detected():
    data = built(lang="en-GB")
    result = converted(data)
    assert (result.lang, result.lang_source) == ("en-GB", "pdf")
    assert not any(n.code.startswith("lang_") for n in result.notices)

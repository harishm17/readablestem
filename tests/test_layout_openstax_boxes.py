"""OpenStax's teacher boxes and key-terms lines (T1-13): terms as a list, level tags kept.

The public demo showed "dependent variable independent variable tangent" as one
paragraph; its printed level tags "[BL][OL] Describe a scenario ..." were taken out of the
paragraph, which readers of the demo called dropped text. The pages are made here
with PyMuPDF and base-14 fonts, with invented text.
"""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.core.types import Element, Kind
from readablestem.pipeline.layout import analyze

BODY = 11.0


def page_with(fill) -> list[Element]:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 80), "Introduction to the section.", fontsize=BODY)
    fill(page)
    return analyze(doc.tobytes()).elements


def terms_line(page: pymupdf.Page, y: float, terms: list[str], gap: float = 13.0) -> None:
    x = 72.0
    for term in terms:
        page.insert_text((x, y), term, fontsize=BODY)
        x += pymupdf.get_text_length(term, fontname="helv", fontsize=BODY) + gap


def test_a_line_of_terms_under_key_terms_is_a_list():
    def fill(page):
        page.insert_text((72, 120), "Section Key Terms", fontsize=16, fontname="hebo")
        terms_line(page, 150, ["dependent variable", "independent variable", "tangent"])
        page.insert_text((72, 200), "The graph of a line has a constant slope.", fontsize=BODY)

    elements = page_with(fill)
    assert [(e.kind.value, e.text) for e in elements[1:]] == [
        ("heading", "Section Key Terms"),
        ("list_item", "dependent variable"),
        ("list_item", "independent variable"),
        ("list_item", "tangent"),
        ("paragraph", "The graph of a line has a constant slope."),
    ]
    items = [e for e in elements if e.kind == Kind.LIST_ITEM]
    assert [e.bbox[0] for e in items] == sorted(e.bbox[0] for e in items)
    assert all(e.list_marker is None for e in items)  # plain bullets, no printed marker


@pytest.mark.parametrize(
    "printed",
    [
        "[BL][OL] Describe a scenario in which you launch a rocket.",
        "[All] Discuss what can be uncovered from this graph.",
    ],
)
def test_openstax_level_tags_at_the_start_of_a_paragraph_stay_as_printed(printed):
    def fill(page):
        page.insert_text((72, 120), printed, fontsize=BODY)

    (paragraph,) = [
        e for e in page_with(fill) if e.text and e.text != "Introduction to the section."
    ]
    assert paragraph.text == printed

"""OpenStax's teacher boxes (T1-13): level tags kept.

In the public demo the printed level tags "[BL][OL] Describe a scenario ..." were taken out of the
paragraph, which readers of the demo called dropped text. The pages are made here
with PyMuPDF and base-14 fonts, with invented text.
"""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.core.types import Element
from readablestem.pipeline.layout import analyze

BODY = 11.0


def page_with(fill) -> list[Element]:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 80), "Introduction to the section.", fontsize=BODY)
    fill(page)
    return analyze(doc.tobytes()).elements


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

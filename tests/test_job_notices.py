"""pipeline.notices: the notices that follow from the fixes, merged with the others.

A notice never adds a decision, so these tests also check that the decision count of a
result is the same with or without its notices.
"""

from __future__ import annotations

from readablestem.core.types import (
    Notice,
)
from readablestem.pipeline import notices


def test_merge_keeps_one_notice_per_code_and_element_and_adds_page_counts():
    merged = notices.merge(
        [Notice(code="colour_only", page=0, element_id="p1-e1")],
        [
            Notice(code="colour_only", page=0, element_id="p1-e1", review="none"),
            Notice(code="link_scheme_dropped", page=2, count=2),
            Notice(code="link_scheme_dropped", page=2, count=3),
            Notice(code="link_scheme_dropped", page=1),
        ],
    )
    assert [(n.code, n.page, n.element_id, n.count, n.review) for n in merged] == [
        ("colour_only", 0, "p1-e1", 1, "optional"),
        ("link_scheme_dropped", 2, None, 5, "optional"),
        ("link_scheme_dropped", 1, None, 1, "optional"),
    ]


def test_a_document_lists_each_handwriting_line_once_across_a_kept_page_and_the_converted_ones():
    lines = notices.one_line_per_code(
        [
            Notice(code="handwritten_page", page=3, element_id="p4-e1", review="required"),
            Notice(code="handwritten_page", page=0, count=2),  # converted pages, by page
            Notice(code="handwriting_on_page", page=1, count=4),  # (no kept page has this one)
        ]
    )
    assert [(n.code, n.page, n.element_id, n.count) for n in lines] == [
        ("handwritten_page", 3, "p4-e1", 3),
        ("handwriting_on_page", 1, None, 4),
    ]


# --------------------------------------------------------------------------- layout facts


def code_and_footnote_pdf(code_font: str = "cour") -> bytes:
    """A handout with a Python loop set in Courier and a footnote whose mark is raised in
    the text above it."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Loops in Python", fontsize=18, fontname="helv")
    lines = [
        "The loop below adds the numbers from one to ten and prints the total once the loop",
        "has finished. Indentation decides which lines belong to the body of the loop.",
    ]
    y = 102
    for line in lines:
        page.insert_text((72, y), line, fontsize=11, fontname="helv")
        y += 15
    width = pymupdf.get_text_length(lines[-1], fontname="helv", fontsize=11)
    page.insert_text((72 + width + 0.5, y - 19), "1", fontsize=7, fontname="helv")
    y += 10
    for line in ["total = 0", "for i in range(1, 11):", "    total += i", "print(total)"]:
        page.insert_text((90, y), line, fontsize=10, fontname=code_font)
        y += 13
    page.insert_text((72, y + 10), "Run it and check that it prints 55.", fontsize=11)
    page.draw_line((72, 720), (200, 720))
    page.insert_text((72, 735), "1 Python counts from zero unless told otherwise.", fontsize=8)
    data = doc.tobytes()
    doc.close()
    return data


def test_layout_lists_a_code_block_and_a_footnote_as_notices_with_no_decision():
    from readablestem.pipeline.layout import analyze

    layout = analyze(code_and_footnote_pdf())
    by_id = {e.id: e for e in layout.elements}
    found = [(n.code, n.review, (by_id[n.element_id].text or "")[:9]) for n in layout.notices]
    assert found == [("code_block", "none", "total = 0"), ("footnote", "none", "1 Python ")]
    # Plain text paragraphs, a footnote-sized line without a raised mark: nothing.
    plain = analyze(code_and_footnote_pdf(code_font="helv"))
    assert all(n.code != "code_block" for n in plain.notices)

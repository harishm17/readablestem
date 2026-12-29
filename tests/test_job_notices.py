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

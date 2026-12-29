"""The model's page order (`pipeline/page_order.py`): what becomes of a reply."""

from __future__ import annotations

from pathlib import Path

import pytest

from readablestem.pipeline.page_order import PageOrderOutput, verify

ITEMS = [
    {"id": "r0", "kind": "line", "text": "Chapter 2 Motion 41"},
    {"id": "r1", "kind": "line", "text": "A ball dropped from rest falls " * 10},
    {"id": "r2", "kind": "line", "text": "with the acceleration of gravity." * 10},
    {"id": "e0", "kind": "equation", "text": "y = g t^2 / 2"},
]
TWO_COLUMNS = Path(__file__).parent / "fixtures" / "layout" / "two_column.pdf"


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        pytest.param(
            {
                "blocks": [
                    {"kind": "paragraph", "items": [2, 1]},
                    {"kind": "equation", "items": [3]},
                ],
                "furniture": [0],
            },
            {
                "blocks": [
                    {"kind": "paragraph", "items": ["r2", "r1"]},
                    {"kind": "equation", "items": ["e0"]},
                ],
                "furniture": ["r0"],
            },
            id="numbers become the page's own item ids",
        ),
        pytest.param(
            {"blocks": [{"kind": "paragraph", "items": [1]}], "furniture": []},
            {"blocks": [{"kind": "paragraph", "items": ["r1"]}], "furniture": []},
            id="items it does not name are left to the rules",
        ),
        pytest.param(
            {"blocks": [{"kind": "paragraph", "items": [0, 9]}], "furniture": []},
            "unknown_number",
            id="a number that is no item",
        ),
        pytest.param(
            {"blocks": [{"kind": "paragraph", "items": [-1]}], "furniture": []},
            "unknown_number",
            id="a negative number",
        ),
        pytest.param(
            {"blocks": [{"kind": "paragraph", "items": [0]}], "furniture": [1, 2]},
            "too_much_furniture",
            id="paragraphs called furniture",
        ),
        pytest.param(
            {"blocks": [{"kind": "paragraph", "items": [1, 2]}], "furniture": [2]},
            "repeated_number",
            id="a number named twice",
        ),
        pytest.param({"blocks": [], "furniture": []}, "no_numbers", id="none named"),
    ],
)
def test_reply_becomes_an_answer_or_no_answer(reply: dict, expected: dict | str) -> None:
    answer, reason = verify(PageOrderOutput.model_validate(reply), ITEMS)
    if isinstance(expected, str):
        assert (answer, reason) == (None, expected)
    else:
        assert (answer, reason) == (expected, None)

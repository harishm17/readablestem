"""The model's page order (`pipeline/page_order.py`, off by default): what becomes of a reply, and
a conversion with the switch on."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import ValidationError

from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import ConversionOptions
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import layout
from readablestem.pipeline.page_order import PageOrderOutput, verify
from readablestem.pipeline.run import convert_pdf
from readablestem.web.job_page import notice_lists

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
        pytest.param(
            {"blocks": [{"kind": "paragraph", "items": ["1"]}], "furniture": []},
            "invalid",
            id="a number sent as text",
        ),
        pytest.param(
            {"blocks": [{"kind": "quote", "items": [1]}], "furniture": []},
            "invalid",
            id="a kind that is not one",
        ),
        pytest.param(
            {"blocks": [{"kind": "paragraph", "items": [1]}], "furniture": [], "notes": "x"},
            "invalid",
            id="a key that is not in the schema",
        ),
    ],
)
def test_reply_becomes_an_answer_or_no_answer(reply: dict, expected: dict | str) -> None:
    if expected == "invalid":
        with pytest.raises(ValidationError):
            PageOrderOutput.model_validate(reply)
        return
    answer, reason = verify(PageOrderOutput.model_validate(reply), ITEMS)
    if isinstance(expected, str):
        assert (answer, reason) == (None, expected)
    else:
        assert (answer, reason) == (expected, None)


def _convert(*, on: bool) -> tuple[object, list[str]]:
    asked: list[str] = []

    def reply(request: object) -> dict:
        text = request.context_text  # type: ignore[attr-defined]
        asked.append(text)
        count = len(text.split("\n"))
        # The first item (the heading line) is furniture; every other line is its own block.
        return {
            "blocks": [{"kind": "paragraph", "items": [n]} for n in range(1, count)],
            "furniture": [0],
        }

    settings = Settings(_env_file=None, env="test", feature_layout_model_order=on)  # type: ignore[call-arg]
    output = convert_pdf(
        TWO_COLUMNS.read_bytes(),
        settings=settings,
        client=FakeVisionClient(responders={"page_order": reply}),
        options=ConversionOptions.from_settings(settings),
        concurrency=1,
    )
    return output.result, asked


def test_switch_on_changes_the_page_and_off_asks_nothing() -> None:
    off, asked_off = _convert(on=False)
    on, asked_on = _convert(on=True)

    assert asked_off == [] and off.page_order is None  # type: ignore[attr-defined]
    assert len(asked_on) == 1  # one request for the one page

    texts_off = [e.text or "" for e in off.elements]  # type: ignore[attr-defined]
    texts_on = [e.text or "" for e in on.elements]  # type: ignore[attr-defined]
    assert any(t.startswith("2.4 Free Fall") for t in texts_off)
    assert not any(t.startswith("2.4 Free Fall") for t in texts_on)  # the model left it out
    assert texts_on != texts_off

    summary = on.page_order  # type: ignore[attr-defined]
    assert (summary.pages, summary.applied_pages, summary.failed) == (1, 1, 0)
    assert summary.furniture == 1
    assert summary.calls == 1


def test_a_model_block_of_a_question_and_its_options_stays_a_question_and_its_options() -> None:
    """The model may hold a question and its options in one block; the page keeps each printed
    option as its own item, as it does with the switch off."""
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 100), "1. Which gas do plants take in?", fontsize=11)
    for k, option in enumerate(["a. Oxygen", "b. Carbon dioxide", "c. Nitrogen", "d. Helium"]):
        page.insert_text((90, 120 + 15 * k), option, fontsize=11)
    page.insert_text((72, 200), "2. Name the organelle that makes ATP.", fontsize=11)
    pdf = document.tobytes()

    def reply(request: object) -> dict:
        count = len(request.context_text.split("\n"))  # type: ignore[attr-defined]
        return {"blocks": [{"kind": "paragraph", "items": list(range(count))}], "furniture": []}

    settings = Settings(_env_file=None, env="test", feature_layout_model_order=True)  # type: ignore[call-arg]
    output = convert_pdf(
        pdf,
        settings=settings,
        client=FakeVisionClient(responders={"page_order": reply}),
        options=ConversionOptions.from_settings(settings),
        concurrency=1,
    )
    texts = [e.text or "" for e in output.result.elements]
    assert not any("Which gas" in t and "Oxygen" in t for t in texts)
    assert any(t.strip().endswith("Carbon dioxide") for t in texts)


def test_a_model_block_across_a_column_break_is_one_block_in_the_models_order() -> None:
    """The rules read the left column first; a block the model names from the right column on to
    the left one goes on from a row of a block the rules put after it, and still joins it."""
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    for k in range(8):
        page.insert_text((50, 100 + 14 * k), f"left column row {k} of the story", fontsize=10)
        page.insert_text((320, 100 + 14 * k), f"right column row {k} of the story", fontsize=10)
    pdf = document.tobytes()

    def reply(request: object) -> dict:
        lines = request.context_text.split("\n")  # type: ignore[attr-defined]
        right = [n for n, line in enumerate(lines) if "right column" in line]
        left = [n for n, line in enumerate(lines) if "left column" in line]
        return {"blocks": [{"kind": "paragraph", "items": right + left}], "furniture": []}

    settings = Settings(_env_file=None, env="test", feature_layout_model_order=True)  # type: ignore[call-arg]
    output = convert_pdf(
        pdf,
        settings=settings,
        client=FakeVisionClient(responders={"page_order": reply}),
        options=ConversionOptions.from_settings(settings),
        concurrency=1,
    )
    texts = [" ".join((e.text or "").split()) for e in output.result.elements]
    assert len(texts) == 1
    assert texts[0].index("right column row 0") < texts[0].index("left column row 0")


def test_a_footnote_the_model_names_is_read_at_the_end_of_the_page() -> None:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    for k in range(3):
        page.insert_text((72, 100 + 60 * k), f"Paragraph number {k} of the body text.", fontsize=11)
    page.insert_text((72, 740), "1 A note printed small at the foot of the page.", fontsize=8)
    pdf = document.tobytes()

    def reply(request: object) -> dict:
        lines = request.context_text.split("\n")  # type: ignore[attr-defined]
        note = next(n for n, line in enumerate(lines) if "A note printed" in line)
        body = [n for n in range(len(lines)) if n != note]
        blocks = [{"kind": "paragraph", "items": [n]} for n in body[:-1]]
        blocks.append({"kind": "footnote", "items": [note]})  # named before the last paragraph
        blocks.append({"kind": "paragraph", "items": [body[-1]]})
        return {"blocks": blocks, "furniture": []}

    settings = Settings(_env_file=None, env="test", feature_layout_model_order=True)  # type: ignore[call-arg]
    output = convert_pdf(
        pdf,
        settings=settings,
        client=FakeVisionClient(responders={"page_order": reply}),
        options=ConversionOptions.from_settings(settings),
        concurrency=1,
    )
    texts = [e.text or "" for e in output.result.elements]
    assert "A note printed" in texts[-1]


def test_the_kinds_the_model_gives_decide_headings_and_list_items() -> None:
    """A line the model calls a heading is one, though it is set in body type; a line set large
    that the model calls a paragraph, a caption or a footnote is not; lines it calls list items
    are items, though no marker is printed."""
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 80), "Light and growth", fontsize=11)
    for k in range(6):
        page.insert_text(
            (72, 110 + 14 * k), f"Plants grow toward the light row {k} of text.", fontsize=11
        )
    page.insert_text((72, 230), "A Large Line Of Type", fontsize=20)
    for k, item in enumerate(["Chlorophyll absorbs light", "Roots take up water"]):
        page.insert_text((72, 280 + 30 * k), item, fontsize=11)
    page.insert_text((72, 380), "Figure 2 Seedlings bend", fontsize=20)
    page.insert_text((72, 430), "7 Measured on the windowsill", fontsize=20)
    pdf = document.tobytes()
    said = {
        "Light and growth": "heading",
        "A Large Line": "paragraph",
        "Chlorophyll": "list_item",
        "Figure 2": "caption",
        "7 Measured": "footnote",
    }

    def reply(request: object) -> dict:
        lines = request.context_text.split("\n")  # type: ignore[attr-defined]
        blocks = []
        for n, line in enumerate(lines):
            kind = next((v for k, v in said.items() if k in line), None)
            if "Roots take" in line:
                kind = "list_item"
            blocks.append({"kind": kind or "paragraph", "items": [n]})
        return {"blocks": blocks, "furniture": []}

    settings = Settings(_env_file=None, env="test", feature_layout_model_order=True)  # type: ignore[call-arg]
    output = convert_pdf(
        pdf,
        settings=settings,
        client=FakeVisionClient(responders={"page_order": reply}),
        options=ConversionOptions.from_settings(settings),
        concurrency=1,
    )
    kinds = {(e.text or "")[:10]: e.kind.value for e in output.result.elements}
    assert kinds["Light and "] == "heading"
    assert kinds["A Large Li"] == "paragraph"
    assert kinds["Chlorophyl"] == kinds["Roots take"] == "list_item"
    assert kinds["Figure 2 S"] == kinds["7 Measured"] == "paragraph"  # large type, not headings


def _refuse(request: object) -> dict:
    raise BudgetExceeded("job_usd", "document spend cap reached")


def _unknown_item(request: object) -> dict:
    return {"blocks": [{"kind": "paragraph", "items": [9999]}], "furniture": []}


def _no_image(*args: object, **kwargs: object) -> bytes:
    raise RuntimeError("the page could not be drawn")


@pytest.mark.parametrize(
    ("reply", "code", "image"),
    [
        (_refuse, "page_order_stopped", None),
        (_unknown_item, "page_order_unchecked", None),
        (_refuse, "page_order_unchecked", _no_image),  # never asked: the image failed first
    ],
)
def test_a_page_the_model_order_did_not_reach_keeps_the_rules_and_the_job_page_says_so(
    reply: Callable[[object], dict],
    code: str,
    image: Callable[..., bytes] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The step is out of budget before it reaches the page, its answer fails the check or its
    image cannot be made: the rules read the page, the document is still ready, and the job
    page lists the page, linked to its review, as worth a look."""
    if image is not None:
        monkeypatch.setattr(layout, "render_page", image)
    settings = Settings(_env_file=None, env="test", feature_layout_model_order=True)  # type: ignore[call-arg]
    result = convert_pdf(
        TWO_COLUMNS.read_bytes(),
        settings=settings,
        client=FakeVisionClient(responders={"page_order": reply}),
        options=ConversionOptions.from_settings(settings),
        concurrency=1,
    ).result

    assert result.page_order is not None and result.page_order.applied_pages == 0
    lines = notice_lists(result).worth_checking
    shown = [line for line in lines if line.code == code]
    assert [(line.where, line.place.startswith("page=1")) for line in shown] == [("Page 1", True)]
    assert notice_lists(result).not_handled == []  # not a decision

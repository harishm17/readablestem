"""The page reader's request and its free-text answers: asked once, replayed, never mistaken
for a structured answer; a picture the provider refuses is sent once more, smaller."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
from pydantic import BaseModel

from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.eval.answers import CachedClient, answer_key
from readablestem.models.fake import FakeVisionClient
from readablestem.models.openai_client import OpenAIVisionClient
from readablestem.models.question import FREE_TEXT_FORMAT, asked
from readablestem.pipeline import page_reader
from readablestem.pipeline.page_align import Frame

ANSWER = "<page_html><p>Hello</p></page_html><page_report>{}</page_report>"


class Plain(BaseModel):
    answer: str


def settings() -> Settings:
    return Settings(_env_file=None, model_provider="anthropic")  # type: ignore[call-arg]


@pytest.fixture
def pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 100), "Hello page reader", fontsize=12)
    page.insert_text((72, 130), "x", fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def test_the_page_readers_answer_is_asked_once_then_replayed(pdf: bytes, tmp_path: Path) -> None:
    built = page_reader.build_request(pdf, 0, model="claude-sonnet-5-5")
    assert built.request.free_text and built.text_layer_lines == 2
    assert "<text_layer>\nL1 Hello page reader\nL2 x\n</text_layer>" in str(
        built.request.context_text
    )
    assert "course_notation" not in str(built.request.context_text)  # none: block absent

    # A free-text key is never a schema key.
    assert asked(settings(), built.request, None)["schema"] == FREE_TEXT_FORMAT
    plain = dataclasses.replace(built.request, free_text=False)
    assert asked(settings(), plain, Plain)["schema"] != FREE_TEXT_FORMAT

    path = tmp_path / "answers.jsonl"
    inner = FakeVisionClient(text_defaults={"page_reader": ANSWER})
    first = CachedClient(inner, path, settings())
    text, call = first.run_text(built.request)
    assert text == ANSWER and call.outcome == "ok" and len(inner.requests) == 1
    assert answer_key(settings(), built.request) in path.read_text()

    offline = CachedClient(None, path, settings())  # a later run that may send nothing
    again, replayed = offline.run_text(built.request)
    assert again == ANSWER and replayed.cost_usd == call.cost_usd and offline.hits == 1

    # An answer that ran into its limit keeps its text and its outcome.
    cut = FakeVisionClient(
        text_defaults={"page_reader": "<page_html><p>Hel"}, text_outcomes={"page_reader": "cut_off"}
    )
    read = page_reader.read_page(cut, pdf, 0, model="claude-sonnet-5-5")
    assert read.cut_off and read.text == "<page_html><p>Hel" and not read.finished

    # OpenAI does not answer in free text: an outcome, nothing sent.
    guard = InMemorySpendGuard(cap_usd=1.0)
    openai_client = OpenAIVisionClient(
        settings(), JobBudget(guard=guard, max_usd=1.0, max_calls=10)
    )
    nothing, skipped = openai_client.run_text(built.request)
    assert nothing is None and skipped.outcome == "skipped" and skipped.cost_usd == 0.0


def test_a_picture_the_provider_would_shrink_is_sent_once_more_at_the_size_it_names(
    pdf: bytes,
) -> None:
    width, height = page_reader.build_request(pdf, 0, model="claude-sonnet-5-5").picture_size
    limit = (width - 300, height - 300)
    fake = FakeVisionClient(text_defaults={"page_reader": ANSWER}, largest_picture=limit)
    read = page_reader.read_page(fake, pdf, 0, model="claude-sonnet-5-5")
    assert [c.outcome for c in read.calls] == ["oversized_image", "ok"]
    assert read.calls[0].picture_limit == list(limit)
    assert read.calls[1].picture_retries == 1 and read.finished and read.text == ANSWER
    assert len(fake.requests) == 2
    assert f"picture size: {width}x{height} px" in str(fake.requests[0].context_text)
    smaller = str(fake.requests[1].context_text).split("picture size: ")[1].split(" px")[0]
    new_width, new_height = (int(n) for n in smaller.split("x"))
    assert new_width <= limit[0] and new_height <= limit[1]


def test_a_half_of_the_page_is_drawn_sharper_than_the_whole_page_and_its_boxes_map_back(
    pdf: bytes,
) -> None:
    """A half is not cut from the shrunk whole-page picture: it is drawn at the highest dpi at
    which it fits the API unshrunk, in a frame (whole size, offset) the answer's boxes are read
    in, so a box in a half lands on the same page region as in the whole-page picture."""
    model = "claude-sonnet-5-5"
    whole = page_reader.build_request(pdf, 0, model=model)
    top = page_reader.build_request(pdf, 0, model=model, half="top")
    bottom = page_reader.build_request(pdf, 0, model=model, half="bottom")
    for half in (top, bottom):
        assert page_reader.fit_picture(*half.picture_size) == half.picture_size  # unshrunk
        assert half.whole_size == top.whole_size  # one frame for both halves
        assert f"Picture size: {half.picture_size[0]}x{half.picture_size[1]} px" in str(
            half.request.context_text
        )
        assert f"whole page {half.whole_size[0]}x{half.whole_size[1]} px" in str(
            half.request.context_text
        )
    assert top.picture_size[1] + bottom.picture_size[1] == top.whole_size[1]
    assert bottom.offset_y == top.picture_size[1] and top.offset_y == 0
    assert top.picture_size[0] > whole.picture_size[0]  # more pixels per inch than the page's

    page = SimpleNamespace(width=612.0, height=792.0)
    for y_pt in (100.0, 700.0):  # a box 40 x 20 pt, in each half
        x_scale, y_scale = (whole.picture_size[0] / 612, whole.picture_size[1] / 792)
        in_whole = (80 * x_scale, y_pt * y_scale, 120 * x_scale, (y_pt + 20) * y_scale)
        expected = Frame(whole.whole_size).points(in_whole, page)  # type: ignore[arg-type]
        half = top if y_pt < 396 else bottom
        scale = half.whole_size[0] / 612
        in_half = (
            80 * scale,
            y_pt * scale - half.offset_y,
            120 * scale,
            (y_pt + 20) * scale - half.offset_y,
        )
        found = Frame(half.whole_size, half.offset_y).points(in_half, page)  # type: ignore[arg-type]
        assert expected is not None and found is not None
        assert all(abs(a - b) < 0.01 * 612 for a, b in zip(expected, found, strict=True))

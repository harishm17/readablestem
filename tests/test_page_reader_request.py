"""The page reader's request and its free-text answers: asked once, replayed, never mistaken
for a structured answer; a picture the provider refuses is sent once more, smaller."""

from __future__ import annotations

import dataclasses
import time
import weakref
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from PIL import Image
from pydantic import BaseModel

from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.eval.answers import CachedClient, answer_key
from readablestem.models.fake import FakeVisionClient
from readablestem.models.openai_client import OpenAIVisionClient
from readablestem.models.question import FREE_TEXT_FORMAT, asked
from readablestem.pipeline import page_reader, page_reader_pass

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
    page.insert_text((72, 160), "words nobody sees", fontsize=12, render_mode=3)
    page.insert_text((72, 190), "too small to see", fontsize=0.5)
    data = doc.tobytes()
    doc.close()
    return data


def test_the_page_readers_answer_is_asked_once_then_replayed(pdf: bytes, tmp_path: Path) -> None:
    built = page_reader.build_request(pdf, 0, model="claude-sonnet-5-6")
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
    read = page_reader.read_page(cut, pdf, 0, model="claude-sonnet-5-6")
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
    width, height = page_reader.build_request(pdf, 0, model="claude-sonnet-5-6").picture_size
    limit = (width - 300, height - 300)
    fake = FakeVisionClient(text_defaults={"page_reader": ANSWER}, largest_picture=limit)
    read = page_reader.read_page(fake, pdf, 0, model="claude-sonnet-5-6")
    assert [c.outcome for c in read.calls] == ["oversized_image", "ok"]
    assert read.calls[0].picture_limit == list(limit)
    assert read.calls[1].picture_retries == 1 and read.finished and read.text == ANSWER
    assert len(fake.requests) == 2
    assert f"picture size: {width}x{height} px" in str(fake.requests[0].context_text)
    smaller = str(fake.requests[1].context_text).split("picture size: ")[1].split(" px")[0]
    new_width, new_height = (int(n) for n in smaller.split("x"))
    assert new_width <= limit[0] and new_height <= limit[1]


def test_readers_of_large_photographs_hold_one_full_picture_between_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A page of a photograph saved at one point a pixel is drawn at tens of millions of pixels,
    and so is the close-up of its figure. Pages read at the same time each held theirs, and the
    conversion ran out of memory and lost pages."""
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=1900, height=1900)
    pdf = doc.tobytes()
    doc.close()
    full: list[weakref.ref[Image.Image]] = []
    most = 0

    def alive() -> int:
        return sum(picture() is not None for picture in full)

    unpack, resize = Image.frombytes, Image.Image.resize

    def unpacked(*args: Any, **kwargs: Any) -> Image.Image:
        nonlocal most
        image = unpack(*args, **kwargs)
        if image.width * image.height > 25_000_000:
            full.append(weakref.ref(image))
            most = max(most, alive())
        return image

    def resized(self: Image.Image, *args: Any, **kwargs: Any) -> Image.Image:
        until = time.monotonic() + 0.5  # the time another reader has to draw its own
        while alive() == 1 and time.monotonic() < until:
            time.sleep(0.01)
        return resize(self, *args, **kwargs)

    monkeypatch.setattr(Image, "frombytes", unpacked)
    monkeypatch.setattr(Image.Image, "resize", resized)
    figure = (
        '<figure data-role="plot" data-enough="yes" data-src="box:400,400,1300,1300">'
        '<p class="summary">A wave that rises and falls.</p></figure>'
    )
    fake = FakeVisionClient(
        text_responders={
            "page_reader": lambda r: f"<page_html><p>Read.</p>{figure}</page_html>",
            "page_reader_figure": lambda r: figure,
        }
    )
    box = (0.0, 0.0, 1900.0, 1900.0)
    read = page_reader_pass.read_pages(fake, settings(), pdf, [0, 1], {}, box_default=box)
    assert [page.outcome for page in read.values()] == ["converted"] * 2
    assert len(full) == 4 and most == 1  # two pages and two close-ups

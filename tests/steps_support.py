"""Shared helpers for the equation and figure step tests (no tests in this module).

The step tests run the production `models.router.call_with_fallback`.
"""

from __future__ import annotations

from collections.abc import Sequence

import pymupdf
import pytest

from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import DocumentResult, Element, ImagePageRecord, Kind, PageRoute
from readablestem.models import make_vision_client
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import page_reader_pass, run
from readablestem.pipeline.image_page import Built
from readablestem.pipeline.pdf_pages import page_facts

# The fields of a figure answer beyond its alt text, for a figure that needs none of them.
NO_FIGURE_DETAILS = {
    "long_description": "",
    "long_description_unsure": False,
    "table": None,
    "values_printed": False,
    "colour_only": False,
}


def make_settings(**kw) -> Settings:
    """Settings that ignore any local .env (thresholds: accept 0.85, abstain 0.4),."""
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def offline_client() -> FakeVisionClient:
    """The client of `--fake`: the page reader gives each typed line back as a paragraph, and
    cannot read a page with none."""
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=1.0), max_usd=1.0, max_calls=100)
    client = make_vision_client(Settings(_env_file=None), budget, fake=True)  # type: ignore[call-arg]
    assert isinstance(client, FakeVisionClient)
    return client


def converted(pdf: bytes) -> DocumentResult:
    """The conversion of `pdf` with that client: its typed lines as paragraphs, with what the file
    itself says of them."""
    return run.convert_pdf(pdf, settings=make_settings(), client=offline_client()).result


def reader_client(*pages: str, **kw) -> FakeVisionClient:
    """The page reader's answers, one a page in the order they are asked for (the last one for
    every page after it): the HTML it writes, or the whole answer with its report."""
    answers = list(pages)

    def answer(_request) -> str:
        page = answers.pop(0) if len(answers) > 1 else answers[0]
        if "<page_report>" in page:
            return page
        return f"<page_html>{page}</page_html><page_report>{{}}</page_report>"

    return FakeVisionClient(text_responders={"page_reader": answer}, **kw)


def blank_pdf(pages: int = 1) -> bytes:
    """Pages with nothing on them, for `pages_read_as`: no words the reading could lack."""
    with pymupdf.open() as doc:
        for _ in range(pages):
            doc.new_page()
        return doc.tobytes()


def pages_read_as(
    monkeypatch: pytest.MonkeyPatch,
    elements: Sequence[Element],
    *,
    pages: int = 1,
    title: str | None = None,
) -> dict[str, object]:
    """`convert_pdf` from the page reader's answers on: every page is typed and the reader made
    `elements` of them, with no request. Returns what the conversion asked for (`pages` and
    `max_pages`)."""
    asked: dict[str, object] = {}

    def read(_pdf: bytes, *, pages: list[int] | None, max_pages: int | None, **_: object):
        asked.update(pages=pages, max_pages=max_pages)
        return page_facts.DocumentFacts(
            page_count=count,
            pages=list(range(count)),
            page_sizes=[(612.0, 792.0)] * count,
            title=title,
            lang="en",
            page_types={},
            kept_pages={},
            routes=[PageRoute(page=n, route="r3", reason="typed_text") for n in range(count)],
            notices=[],
            deck_pages={},
            line_break=lambda before, after: (before, after),
        )

    def read_pages(_client, _settings, _pdf: bytes, numbers: Sequence[int], *_, **__):
        return {
            n: page_reader_pass.ReaderOutcome(
                n,
                built=Built(
                    n,
                    [e for e in elements if e.page == n],
                    {},
                    ImagePageRecord(page=n, outcome="converted"),
                ),
                outcome="ok",
            )
            for n in numbers
        }

    count = pages
    monkeypatch.setattr(page_facts, "read", read)
    monkeypatch.setattr(page_reader_pass, "read_pages", read_pages)
    return asked


def equation_element(
    *,
    display: str | None = "block",
    text: str | None = None,
    element_id: str = "p1-e3",
    reasons: list[str] | None = None,
) -> Element:
    return Element(
        id=element_id,
        kind=Kind.EQUATION,
        page=0,
        bbox=(72.0, 100.0, 300.0, 130.0),
        order=3,
        text=text,
        display=display,  # type: ignore[arg-type]
        reasons=reasons or [],
    )


def figure_element(
    *,
    bbox: tuple[float, float, float, float] = (72.0, 200.0, 400.0, 420.0),
    caption: str | None = None,
    element_id: str = "p1-e5",
) -> Element:
    return Element(id=element_id, kind=Kind.FIGURE, page=0, bbox=bbox, order=5, caption=caption)

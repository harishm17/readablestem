"""Figure descriptions: binding to gold figures, the sampled judge, its cost and interval."""

from __future__ import annotations

import io
import json

import pytest
from PIL import Image

from readablestem.core.budget import BudgetExceeded, InMemorySpendGuard, JobBudget
from readablestem.eval.invented import figures, read
from readablestem.models.fake import FakeVisionClient
from test_eval_support import settings

NO_ERROR = {"conveys_key_information": True, "factual_error": False, "score": 4, "confidence": 0.8}
ERROR = {"conveys_key_information": True, "factual_error": True, "score": 2, "confidence": 0.7}


def image_bytes(fmt: str = "PNG", color: str = "red") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 5), color).save(buffer, format=fmt)
    return buffer.getvalue()


def reference(number, caption, alt="", image=None, ident=None):
    return figures.FigureReference(
        ident or f"openstax/physics/p/fig-{number}", number, caption, alt, None, image
    )


def description(text, caption=None, image=None, source="alt", authored=False):
    return read.Description(text, source, 1, caption, image, authored)


# ------------------------------------------------------------------ the judge


def make_items(n):
    return [
        figures.JudgeItem(
            f"o#{i}", "alt", f"A graph number {i}.", "Figure 1.1", "ref", image_bytes(color=c)
        )
        for i, c in zip(
            range(n), ["red", "green", "blue", "black", "white", "gray"] * 5, strict=False
        )
    ]


def test_judge_sample_counts_factual_errors_with_an_interval_and_the_cost():
    items = make_items(6)
    calls = iter([ERROR, NO_ERROR, NO_ERROR, ERROR, NO_ERROR, NO_ERROR])
    client = FakeVisionClient(responders={"judge": lambda request: next(calls)})
    result = figures.judge_sample(
        items,
        population=9,
        skipped={"no_image": 3},
        client=client,
        settings=settings(),
        k=6,
        seed="s",
    )
    data = result.to_dict()
    assert (data["population"], data["judgeable"], data["sampled"], data["answered"]) == (
        9,
        6,
        6,
        6,
    )
    assert data["factual_error"] == 2 and data["rate"] == pytest.approx(1 / 3)
    low, high = data["wilson95"]
    assert low < 1 / 3 < high
    assert data["census"] is True and data["skipped"] == {"no_image": 3}
    assert data["judge_cost_usd"] > 0
    assert data["judge_model"] == "gpt-6.1-sol" and data["judge_prompt"].startswith("judge_figure-")
    assert data["by_source"]["alt"] == {"answered": 6, "factual_error": 2}
    assert json.dumps(data)


def test_the_spend_cap_stops_the_run():
    budget = JobBudget(InMemorySpendGuard(cap_usd=0.0001), max_usd=0.0001, max_calls=10)
    client = FakeVisionClient(defaults={"judge": NO_ERROR}, budget=budget)
    with pytest.raises(BudgetExceeded):
        figures.judge_sample(
            make_items(3),
            population=3,
            skipped={},
            client=client,
            settings=settings(),
            k=3,
            seed="s",
        )

"""What the pen strokes of a handwritten vector page add to the image page pass
(`pipeline.image_page_vector`): the leftover-ink check. No model is asked.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from image_page_support import block
from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import Fix
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import run

HANDWRITING = Path(__file__).parent / "fixtures" / "handwriting"


def ink_pdf() -> bytes:
    return (HANDWRITING / "ink_no_layer.pdf").read_bytes()


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, feature_page_reader=False, feature_image_pages=True, **kw)  # type: ignore[call-arg]


def convert(*, blocks: list[dict[str, Any]], latex: str = "x", **config: Any):
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        responders={
            "image_page": lambda r: {"blocks": blocks},
            "equation": lambda r: {"is_equation": True, "latex": latex, "confidence": 0.95},
        },
        budget=budget,
    )
    result = run.convert_pdf(ink_pdf(), settings=settings(**config), client=fake).result
    return result, fake


def test_ink_the_reading_left_out_is_an_omission_decision_found_from_the_strokes():
    top_left = block("equation", latex="x", x0=130, y0=90, x1=260, y1=130)
    result, _ = convert(blocks=[top_left])
    omitted = [f for f in result.fixes if any(c.code == "omitted_region" for c in c_(f))]
    assert omitted and all(f.review == "required" for f in omitted)
    assert result.image_pages is not None and result.image_pages.per_page[0].omitted >= 1


def c_(fix: Fix):
    return [c for c in fix.checks if not c.passed]

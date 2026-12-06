"""What the pen strokes of a handwritten vector page add to the image page pass
(`pipeline.image_page_vector`): clean pictures drawn from the strokes, the case check, the script
check and the leftover-ink check. The strokes are generated (a glyph is one diagonal stroke of a
known height at a known place) and the readings are written by hand: no model is asked.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image

from image_page_support import block
from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import (
    IMAGE_PAGE_REASON,
    Element,
    Fix,
    Kind,
)
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import run
from readablestem.pipeline.ink_strokes import Stroke

HANDWRITING = Path(__file__).parent / "fixtures" / "handwriting"
BASE = 100.0  # the baseline of the generated lines


def stroke(x0: float, y0: float, x1: float, y1: float, colour: str = "#101020") -> Stroke:
    """A pen stroke from one corner of a box to the other (a glyph of that size)."""
    pts = tuple((x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * i / 8) for i in range(9))
    return Stroke(pts, colour, 1.0, 1.2, 0, "path")


def glyph(x: float, height: float, bottom: float = BASE, width: float = 6.0, **kw: Any) -> Stroke:
    return stroke(x, bottom - height, x + width, bottom, **kw)


# ---------------------------------------------------------------------------- checks


def equation(page: int = 0, *, bbox=(90, 80, 200, 112), parent: str | None = None, id_="eq"):
    return Element(
        id=id_,
        kind=Kind.EQUATION,
        page=page,
        bbox=bbox,
        order=0,
        reasons=[IMAGE_PAGE_REASON],
        parent_id=parent,
    )


# -------------------------------------------------------------------------- the pages


def ink_pdf() -> bytes:
    return (HANDWRITING / "ink_no_layer.pdf").read_bytes()


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, feature_image_pages=True, **kw)  # type: ignore[call-arg]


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


EXPRESSION = block("equation", latex="x", x0=130, y0=90, x1=920, y1=220)


def equation_picture(fake: FakeVisionClient) -> Image.Image:
    request = next(r for r in fake.requests if r.step == "equation")
    return Image.open(io.BytesIO(request.images[0]))


def test_the_model_is_sent_the_picture_drawn_from_the_strokes():
    _, fake = convert(blocks=[EXPRESSION], image_pages_vector_crops=True)
    with equation_picture(fake) as image:
        assert image.mode == "L"
    _, fake = convert(blocks=[EXPRESSION])  # off by default: the ordinary crop
    with equation_picture(fake) as image:
        assert image.mode == "RGB"


def test_ink_the_reading_left_out_is_an_omission_decision_found_from_the_strokes():
    top_left = block("equation", latex="x", x0=130, y0=90, x1=260, y1=130)
    result, _ = convert(blocks=[top_left])
    omitted = [f for f in result.fixes if any(c.code == "omitted_region" for c in c_(f))]
    assert omitted and all(f.review == "required" for f in omitted)
    assert result.image_pages is not None and result.image_pages.per_page[0].omitted >= 1


def c_(fix: Fix):
    return [c for c in fix.checks if not c.passed]

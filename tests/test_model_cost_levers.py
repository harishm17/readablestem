"""The model-cost settings (T3-22, T3-24, T2-19): each is off by default, changes
only what it names, and leaves the full-size picture to review and the second check."""

from __future__ import annotations

import io
from typing import Any

import pytest
from PIL import Image

from readablestem.models.base import VisionRequest
from readablestem.models.images import shrink_png
from readablestem.models.openai_client import PNG_SIGNATURE
from test_steps_support import (
    make_settings,
    use_fallback_router,
)

OPUS, SONNET, HAIKU = "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"
PNG = b"\x89PNG crop"
ALT = "Line graph of position versus time: position rises steadily, then levels off at 5 km."


def claude(**kw: Any):
    return make_settings(model_provider="anthropic", anthropic_api_key="sk-ant-x", **kw)


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


def eq(latex: str = "x", confidence: float = 0.95) -> dict:
    return {"is_equation": True, "latex": latex, "confidence": confidence}


def fig(confidence: float = 0.95) -> dict:
    return {"figure_type": "chart", "decorative": False, "alt": ALT, "confidence": confidence}


def png_of(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, format="PNG")
    return out.getvalue()


# ------------------------------------------------------------------ T3-22 effort


def request(**kw: Any) -> VisionRequest:
    fields: dict[str, Any] = {
        "step": "equation",
        "model": OPUS,
        "prompt_version": "equation-test",
        "instructions": "Transcribe.",
        "images": [PNG_SIGNATURE + b"x"],
        "context_text": "the text near it",
    }
    fields.update(kw)
    return VisionRequest(**fields)


# ------------------------------------------------------------------ T3-24 downscale


def test_shrink_png_scales_the_long_side_and_never_up():
    big = png_of(2000, 1000)
    small = shrink_png(big, 800)
    assert Image.open(io.BytesIO(small)).size == (800, 400)
    assert shrink_png(big, None) is big
    assert shrink_png(small, 800) is small
    assert shrink_png(b"not a png", 800) == b"not a png"


# ------------------------------------------------------------ T2-19 accept per model

"""An equation that is a picture (T2-3) has no text layer to check the reading against, so a
usable reading is always a decision (`equation.no_text_layer`), without a second reading."""

from __future__ import annotations

import pytest

from readablestem.config import MAIN_MODEL
from readablestem.core.types import Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import equation_images
from readablestem.pipeline.equation_step import NO_TEXT_LAYER_CODE, transcribe
from test_steps_support import equation_element, make_settings, use_fallback_router

PNG = b"\x89PNG picture of an equation"
SETTINGS = make_settings()


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


def client(answer: dict) -> FakeVisionClient:
    return FakeVisionClient(responders={"equation": lambda req: answer})


def picture(**kw):
    element = equation_element(display="inline", text=None, **kw)
    return element.model_copy(update={"reasons": [equation_images.REASON]})


@pytest.mark.parametrize(
    ("confidence", "status", "review"),
    [
        (0.98, Status.ACCEPTED, "optional"),
        # nothing holds the reading, so a confidence under the line asks, as a picture's does
        (0.1, Status.NEEDS_REVIEW, "required"),
    ],
)
def test_a_reading_of_a_picture_has_no_text_layer_to_check_and_that_is_a_note(
    confidence, status, review
):
    fake = client({"is_equation": True, "latex": r"\frac{T}{18}", "confidence": confidence})
    fix = transcribe(picture(), PNG, client=fake, settings=SETTINGS)
    assert fix.status is status and fix.review == review
    assert [c.code for c in fix.failed_checks] == [NO_TEXT_LAYER_CODE]
    assert fix.equation is not None and fix.equation.latex == r"\frac{T}{18}"
    assert [r.model for r in fake.requests] == [MAIN_MODEL]  # the main model reads it first


def test_a_picture_that_is_not_an_equation_is_abstained_not_checked():
    fake = client({"is_equation": False, "latex": "", "confidence": 0.9})
    fix = transcribe(picture(), PNG, client=fake, settings=SETTINGS)
    assert fix.status is Status.ABSTAINED and fix.reason == "not_equation"
    assert NO_TEXT_LAYER_CODE not in {c.code for c in fix.checks}

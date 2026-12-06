"""A confident equation answer that still waits for a decision (half a fraction).

The main model reads every equation first and alone; the cheap model only answers when the
main one cannot (`fallback_not_reread`, `test_steps_equation.py`).
"""

from __future__ import annotations

import pytest

from readablestem.config import CHEAP_MODEL, MAIN_MODEL
from readablestem.core.types import Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import equation_step
from readablestem.pipeline.equation_step import transcribe
from test_steps_support import equation_element, make_settings, use_fallback_router

PNG = b"\x89PNG equation crop"
SETTINGS = make_settings()


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


def out(latex: str = "x_0", confidence: float = 0.95, is_eq=True):
    return {"is_equation": is_eq, "latex": latex, "confidence": confidence}


def by_model(**answers) -> FakeVisionClient:
    table = {MAIN_MODEL: answers.get("main"), CHEAP_MODEL: answers.get("cheap")}
    return FakeVisionClient(responders={"equation": lambda req: table[req.model]})


def run(client, witness: str | None = None, **element):
    element = {"display": "inline", "text": "x0"} | element
    el = equation_element(**element)
    if witness is not None:  # a second reader that agrees
        el = el.model_copy(update={"witness_latex": witness, "witness_status": "match"})
    return transcribe(el, PNG, client=client, settings=SETTINGS)


def models(client: FakeVisionClient) -> list[str]:
    return [r.model for r in client.requests]


def test_half_a_fraction_is_never_accepted_without_a_decision():
    # Layout found a bar against the region with glyphs on its other side: the crop shows
    # half of a fraction. A confident, passing answer still waits for a decision, with the
    # reason as a failed check.
    client = by_model(main=out("Q(x)", 0.99))
    fix = run(client, text="Q(x)", reasons=["half a fraction"])
    assert fix.status is Status.NEEDS_REVIEW and fix.review == "required"
    assert [c.code for c in fix.failed_checks] == [equation_step.HALF_FRACTION_CODE]
    assert models(client) == [MAIN_MODEL]  # a second reading cannot show the other half

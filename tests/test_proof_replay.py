"""Recording and replaying model answers: keys, ordering, misses, stand-in pictures."""

from __future__ import annotations

import io

from PIL import Image
from pydantic import BaseModel

from readablestem.core.types import ModelCall
from readablestem.models.base import VisionRequest
from readablestem.proof import replay
from readablestem.proof.replay import AnswerSet, ReplayClient


class Answer(BaseModel):
    value: str


def png(color: int = 255, size: tuple[int, int] = (6, 4)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (color, color, color)).save(out, format="PNG")
    return out.getvalue()


def request(**changes) -> VisionRequest:
    base = {
        "step": "equation",
        "model": "m",
        "prompt_version": "v1",
        "instructions": "Read it.",
        "images": [png()],
    }
    return VisionRequest(**(base | changes))


def call(outcome: str = "ok") -> dict:
    return ModelCall(
        step="equation", model="m", prompt_version="v1", outcome=outcome, cost_usd=0.01
    ).model_dump(mode="json")


def model_row(req: VisionRequest, value: str | None, *, outcome: str = "ok") -> dict:
    return {
        "t": "model",
        "k": replay.request_key(req),
        "step": req.step,
        "payload": None if value is None else {"value": value},
        "call": call(outcome),
    }


# ----------------------------------------------------------------------------- keys


def test_a_key_changes_with_anything_the_request_carried():
    base = replay.request_key(request())
    assert base == replay.request_key(request())  # stable
    for change in (
        {"model": "m2"},
        {"prompt_version": "v2"},
        {"instructions": "Read it twice."},
        {"images": [png(1)]},
        {"images": [png(), png()]},
        {"context_text": "near the equation"},
        {"max_output_tokens": 2048},
        {"image_detail": "low"},
        {"step": "figure"},
    ):
        assert replay.request_key(request(**change)) != base, change


# ------------------------------------------------------------------- answer storage


def test_the_same_request_is_answered_in_recorded_order_then_cycles():
    req = request()
    # A recording made before 2026-12-14 holds the answers of a second check that is gone.
    old = {"t": "verify", "k": "k", "verdict": {"reason_code": "ok"}}
    answers = AnswerSet([model_row(req, "first"), old, model_row(req, "second")])
    client = ReplayClient(answers)
    got = [client.run(req, Answer)[0] for _ in range(3)]
    assert [g.value for g in got if g] == ["first", "second", "first"]
    assert answers.stats.requests == 3 and answers.stats.reused == 1
    assert answers.stats.misses == []


def test_a_recorded_failure_is_replayed_as_the_failure_it_was():
    req = request()
    answers = AnswerSet([model_row(req, None, outcome="refused")])
    parsed, made = ReplayClient(answers).run(req, Answer)
    assert parsed is None and made.outcome == "refused" and made.cost_usd == 0.01
    assert answers.stats.misses == []

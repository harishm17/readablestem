"""Reader B adapters (models/math_readers): fake transports only, nothing leaves the process."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded, InMemorySpendGuard, JobBudget, Reservation
from readablestem.models.math_readers import (
    ReadRequest,
    build_readers,
    engine,
    prompt,
)
from readablestem.models.math_readers.claude_reader import ClaudeReader
from readablestem.models.math_readers.fake import FakeTransport, json_reply
from readablestem.models.math_readers.openai_vision import OpenAIReader
from readablestem.models.math_readers.transport import HttpReply
from readablestem.observability.logging import FIELDS_ATTR

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
SECRET_LATEX = "\\frac{SECRETCONTENT}{2}"


def make_settings(**kw: Any) -> Settings:
    base: dict[str, Any] = {
        "anthropic_api_key": "sk-ant-test",
        "openai_api_key": "sk-openai-test",
        "model_max_retries": 2,
    }
    return Settings(_env_file=None, **{**base, **kw})  # type: ignore[call-arg]


class RecordingBudget(JobBudget):
    def __init__(self, cap: float = 1.0, max_calls: int = 1) -> None:
        super().__init__(guard=InMemorySpendGuard(cap_usd=cap), max_usd=cap, max_calls=max_calls)
        self.reserved: list[float] = []
        self.settled: list[float] = []

    def reserve(self, amount_usd: float, *, count_call: bool = True) -> Reservation:
        reservation = super().reserve(amount_usd, count_call=count_call)
        self.reserved.append(amount_usd)
        return reservation

    def settle(self, reservation: Reservation, actual_usd: float) -> None:
        self.settled.append(actual_usd)
        super().settle(reservation, actual_usd)


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []
    monkeypatch.setattr(engine, "_sleep", delays.append)
    return delays


ANSWER = {
    "candidates": [
        {"latex": "$\\frac{1}{2}$", "confidence": 0.9},
        {"latex": "\\frac{1}{2}", "confidence": 0.4},  # same after cleaning: dropped
        {"latex": "\\frac{7}{2}", "confidence": 3},  # clamped
    ]
}


def claude_message(text: str | None = None, **over: Any) -> HttpReply:
    body: dict[str, Any] = {
        "type": "message",
        "stop_reason": "end_turn",
        "content": [{"type": "text", "text": text if text is not None else _dump(ANSWER)}],
        "usage": {"input_tokens": 1000, "output_tokens": 100},
    }
    body.update(over)
    return json_reply(body)


def openai_response(text: str | None = None, **over: Any) -> HttpReply:
    body: dict[str, Any] = {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "content": [
                    {"type": "output_text", "text": text if text is not None else _dump(ANSWER)}
                ],
            }
        ],
        "usage": {"input_tokens": 1000, "output_tokens": 100},
    }
    body.update(over)
    return json_reply(body)


def _dump(obj: object) -> str:
    import json

    return json.dumps(obj)


def claude(script: list, budget: JobBudget | None = None, **kw: Any):
    transport = FakeTransport(script)
    budget = budget or RecordingBudget()
    return ClaudeReader(make_settings(**kw), budget, transport=transport), transport, budget


def openai(script: list, budget: JobBudget | None = None, **kw: Any):
    transport = FakeTransport(script)
    budget = budget or RecordingBudget()
    return OpenAIReader(make_settings(**kw), budget, transport=transport), transport, budget


READERS = [claude, openai]


# ------------------------------------------------------------------ request and answer


@pytest.mark.parametrize("make,ok", [(claude, claude_message), (openai, openai_response)])
@pytest.mark.parametrize("text", ["not json", '{"candidates": "x"}', "[]", ""])
def test_unusable_output_is_invalid_output(make, ok, text):
    reader, _, _ = make([ok(text)])
    result = reader.read(ReadRequest(PNG))
    assert (result.candidates, result.call.outcome) == ([], "invalid_output")


# ------------------------------------------------------------------ what is sent


def test_openai_request_is_not_stored_and_carries_the_key_in_a_header():
    reader, transport, _ = openai([openai_response()])
    reader.read(ReadRequest(PNG))
    (sent,) = transport.sent
    body = sent.json()
    assert sent.url == "https://api.openai.com/v1/responses"
    assert body["store"] is False
    assert sent.headers["authorization"] == "Bearer sk-openai-test"
    assert "sk-openai-test" not in sent.url
    assert body["text"]["format"]["strict"] is True
    assert body["instructions"] == prompt.INSTRUCTIONS


# ------------------------------------------------------------------ budget


@pytest.mark.parametrize("make,ok", [(claude, claude_message), (openai, openai_response)])
def test_a_worst_case_is_reserved_before_the_send_and_settled_at_the_usage(make, ok):
    reader, _transport, budget = make([ok()])
    reader.read(ReadRequest(PNG))
    assert len(budget.reserved) == 1
    assert 0 < budget.settled[0] < budget.reserved[0]
    assert budget.calls == 0  # an optional second reading does not use the job's call cap
    assert budget.spent_usd == pytest.approx(budget.settled[0])


# ------------------------------------------------------------------ refusals


def test_claude_refusal_is_refused_and_billed_at_its_usage():
    reader, _, _ = claude([claude_message("", stop_reason="refusal")])
    result = reader.read(ReadRequest(PNG))
    assert (result.candidates, result.call.outcome) == ([], "refused")
    assert result.call.cost_usd > 0


def test_openai_refusal_part_is_refused():
    body = {
        "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}],
        "usage": {"input_tokens": 900, "output_tokens": 5},
    }
    reader, _, _ = openai([json_reply(body)])
    result = reader.read(ReadRequest(PNG))
    assert (result.candidates, result.call.outcome) == ([], "refused")


# ------------------------------------------------------------------ logs


@pytest.mark.parametrize("make,ok", [(claude, claude_message), (openai, openai_response)])
def test_logs_carry_no_content_and_no_key(make, ok, caplog):
    answer = _dump({"candidates": [{"latex": SECRET_LATEX, "confidence": 0.5}]})
    reader, _, _ = make([json_reply({"x": SECRET_LATEX}, 500), ok(answer)])
    with caplog.at_level(logging.DEBUG):
        reader.read(ReadRequest(PNG))
    lines = [
        f"{r.getMessage()} {getattr(r, FIELDS_ATTR, {})}"
        for r in caplog.records
        if r.name.startswith("readablestem")
    ]
    assert lines
    text = "\n".join(lines)
    assert "SECRETCONTENT" not in text
    assert "sk-ant-test" not in text and "sk-openai-test" not in text
    assert "math_reader_call" in text


# ------------------------------------------------------------------ sub-cap, gates, filter


def test_the_reader_sub_cap_stops_readers_without_touching_the_job_cap():
    job = RecordingBudget(cap=10.0)
    settings = make_settings(math_reader_claude_enabled=True, math_reader_max_usd_per_job=0.01)
    transport = FakeTransport([claude_message()] * 20)
    reader = build_readers(settings, job, transport=transport)["claude"]
    reads = 0
    with pytest.raises(BudgetExceeded) as caught:
        for _ in range(20):
            reader.read(ReadRequest(PNG))
            reads += 1
    assert caught.value.scope == "reader_usd"
    assert 0 <= reads < 20
    assert job.spent_usd <= 0.01 + 1e-9 and job.calls == 0  # the job keeps the rest

"""The answers file: a request is asked once, then replayed; what changes the answer asks again."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from readablestem.config import Settings
from readablestem.eval.answers import CachedClient, load_rows
from readablestem.models.anthropic_client import PNG_SIGNATURE
from readablestem.models.base import VisionRequest
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import page_reader
from readablestem.pipeline.equation_step import EquationOutput

PNG = PNG_SIGNATURE + b"one crop"
ANSWER = {"is_equation": True, "latex": "x^2", "confidence": 0.9}


def settings(**kw: Any) -> Settings:
    kw.setdefault("model_provider", "anthropic")
    kw.setdefault("anthropic_api_key", "sk-ant-test")
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def request(**kw: Any) -> VisionRequest:
    fields: dict[str, Any] = {
        "step": "equation",
        "model": "claude-opus-5-6",
        "prompt_version": "equation-test",
        "instructions": "Transcribe.",
        "images": [PNG],
    }
    fields.update(kw)
    return VisionRequest(**fields)


def test_a_request_is_asked_once_and_replayed_with_its_recorded_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "answers.jsonl"
    inner = FakeVisionClient(defaults={"equation": ANSWER})
    first = CachedClient(inner, path, settings())
    parsed, call = first.run(request(), EquationOutput)
    assert parsed is not None and parsed.latex == "x^2"
    assert len(inner.requests) == 1 and first.misses == 1
    # Answered live, so not unanswered: a live held-out run once set every document apart.
    assert first.unanswered == 0

    again = CachedClient(inner, path, settings())  # a later run, same file
    parsed2, call2 = again.run(request(), EquationOutput)
    assert parsed2 == parsed and call2.cost_usd == call.cost_usd
    assert len(inner.requests) == 1  # nothing was sent
    assert again.hits == 1 and again.replayed_cost_usd == call.cost_usd

    # A page picture shrunk to be sent is known by the pixels sent, as its plain bytes are.
    monkeypatch.setattr(page_reader, "MAX_PICTURE_BYTES", 20_000)
    whole = Image.effect_noise((200, 200), 90).convert("RGB")
    shrunk, png = page_reader.encode_picture(whole)
    assert shrunk.size < whole.size
    again.run(request(images=[bytes(png)]), EquationOutput)
    again.run(request(images=[png]), EquationOutput)
    assert again.hits == 2 and len(inner.requests) == 2


def test_a_request_changed_in_anything_it_carries_asks_again(tmp_path: Path) -> None:
    inner = FakeVisionClient(defaults={"equation": ANSWER})
    client = CachedClient(inner, tmp_path / "a.jsonl", settings())
    changes: tuple[dict[str, Any], ...] = (
        {},
        {"model": "claude-sonnet-5-6"},
        {"prompt_version": "equation-test-2"},
        {"instructions": "Transcribe twice."},
        {"images": [PNG + b"!"]},
        {"images": [PNG, PNG]},
        {"context_text": "near the equation"},
        {"image_detail": "low"},
    )
    for change in changes:
        client.run(request(**change), EquationOutput)
    assert len(inner.requests) == len(changes) and client.hits == 0
    client.run(request(), EquationOutput)
    assert len(inner.requests) == len(changes) and client.hits == 1


def test_answers_recorded_twice_come_back_in_order_and_a_failure_as_the_failure(
    tmp_path: Path,
) -> None:
    path = tmp_path / "answers.jsonl"
    client = CachedClient(FakeVisionClient(defaults={"equation": ANSWER}), path, settings())
    client.run(request(), EquationOutput)
    row = load_rows(path)[0]
    refused = {**row, "payload": None}
    refused["call"] = {**row["call"], "outcome": "refused", "cost_usd": 0.01}
    path.write_text("".join(json.dumps(r) + "\n" for r in (row, refused)), encoding="utf-8")

    replay = CachedClient(None, path, settings())
    got = [replay.run(request(), EquationOutput) for _ in range(3)]
    assert [parsed is not None for parsed, _ in got] == [True, False, True]
    assert (got[1][1].outcome, got[1][1].cost_usd) == ("refused", 0.01)


def test_offline_refuses_a_missing_answer_and_sends_nothing(tmp_path: Path) -> None:
    client = CachedClient(None, tmp_path / "none.jsonl", settings())
    parsed, call = client.run(request(), EquationOutput)
    assert parsed is None and call.outcome == "refused" and call.cost_usd == 0.0
    assert not (tmp_path / "none.jsonl").exists()


def test_a_run_stops_paying_for_new_answers_at_its_limit(tmp_path: Path) -> None:
    path = tmp_path / "answers.jsonl"
    inner = FakeVisionClient(defaults={"equation": ANSWER})
    first = CachedClient(inner, path, settings())
    _, paid = first.run(request(), EquationOutput)
    assert paid.cost_usd > 0

    # The limit is for the process and the file: a second client finds it spent. What the
    # file already holds is still answered, and is not counted as spending.
    capped = CachedClient(inner, path, settings(), live_limit_usd=paid.cost_usd)
    parsed, call = capped.run(request(images=[PNG + b"2"]), EquationOutput)
    assert parsed is None and call.outcome == "refused" and call.cost_usd == 0.0
    assert capped.run(request(), EquationOutput)[0] is not None
    assert len(inner.requests) == 1 and len(load_rows(path)) == 1

    # A call still out holds its estimate: a second call that would carry the run past the
    # limit is refused before it is sent, not paid for after both started under it.
    started, finish = threading.Event(), threading.Event()

    class Slow(FakeVisionClient):
        def estimate_usd(self, _request: VisionRequest) -> float:
            return paid.cost_usd

        def run(self, *args: Any, **kwargs: Any) -> Any:
            started.set()
            finish.wait(5)
            return super().run(*args, **kwargs)

    slow = Slow(defaults={"equation": ANSWER})
    side = CachedClient(slow, tmp_path / "b.jsonl", settings(), live_limit_usd=1.5 * paid.cost_usd)
    first_call = threading.Thread(target=side.run, args=(request(), EquationOutput))
    first_call.start()
    assert started.wait(5)
    parsed, call = side.run(request(images=[PNG + b"3"]), EquationOutput)
    finish.set()
    first_call.join(5)
    assert parsed is None and call.outcome == "refused" and len(slow.requests) == 1


def test_a_raised_output_cap_replays_finished_answers_and_asks_again_for_cut_off_ones(
    tmp_path: Path,
) -> None:
    path = tmp_path / "answers.jsonl"
    inner = FakeVisionClient(defaults={"equation": ANSWER})
    CachedClient(inner, path, settings()).run(request(max_output_tokens=1000), EquationOutput)

    offline = CachedClient(None, path, settings())
    parsed, call = offline.run(request(max_output_tokens=2000), EquationOutput)
    assert parsed is not None and call.outcome == "ok" and offline.raised_cap == 1
    # A lower cap than the recording's is never answered from it.
    assert offline.run(request(max_output_tokens=500), EquationOutput)[0] is None

    rows = load_rows(path)
    rows[0]["call"]["outcome"] = "cut_off"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    parsed, call = CachedClient(None, path, settings()).run(
        request(max_output_tokens=2000), EquationOutput
    )
    assert parsed is None and call.outcome == "refused"

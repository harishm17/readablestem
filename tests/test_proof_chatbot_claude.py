"""The chatbot recipe on Claude: the request, the cost, the statuses, the arms and the number
of runs a recording says it made. No network: the Messages client is a scripted stand-in."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pymupdf
import pytest

from readablestem.proof import chatbot


class FakeMessages:
    """`client.messages` of the Anthropic SDK: `count_tokens` and a streaming `stream`."""

    def __init__(
        self,
        text: str = "```html\n<h2>Speed</h2>\n```",
        stop: str = "end_turn",
        fail: list[str] | None = None,
        input_tokens: int = 1000,
        output_tokens: int = 2000,
        count_fail: int = 0,
        count_error: Exception | None = None,
    ):
        self.count_fail = count_fail
        self.count_error = count_error
        self.text = text
        self.stop = stop
        self.fail = fail or []
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.calls = 0
        self.sent: list[dict] = []
        self.counted: list[dict] = []

    def count_tokens(self, **kwargs):
        self.counted.append(kwargs)
        if self.count_error is not None:
            raise self.count_error
        if self.count_fail:
            self.count_fail -= 1
            raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))
        return SimpleNamespace(input_tokens=self.input_tokens)

    def stream(self, **kwargs):
        self.sent.append(kwargs)
        self.calls += 1
        if self.fail:
            name = self.fail.pop(0)
            raise type(name, (Exception,), {})("x")
        usage = SimpleNamespace(
            input_tokens=self.input_tokens,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
            output_tokens=self.output_tokens,
            output_tokens_details=SimpleNamespace(thinking_tokens=500),
            iterations=None,
        )
        blocks = [SimpleNamespace(type="thinking", thinking="hmm")]
        if self.text:
            blocks.append(SimpleNamespace(type="text", text=self.text))
        message = SimpleNamespace(
            content=blocks, stop_reason=self.stop, usage=usage, model=kwargs["model"]
        )

        class Stream:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *_exc):
                return False

            def get_final_message(self_inner):
                return message

        return Stream()


def _client(**kwargs):
    return SimpleNamespace(messages=FakeMessages(**kwargs))


def _pdf(path: Path) -> Path:
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "A short test page about velocity.")
        doc.save(path)
    return path


@pytest.fixture
def one_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(chatbot, "page_pngs", lambda _p: [b"png-1", b"png-2"])
    return {"book/page": _pdf(tmp_path / "book__page.pdf")}


OPUS = chatbot.ARM_BY_ID["chatbot-opus-purdue"]
HAIKU = chatbot.ARM_BY_ID["chatbot-haiku-purdue"]


def _meta(out: Path, arm: chatbot.ChatArm, stem: str = "book__page.run1") -> dict:
    return json.loads((out / arm.id / f"{stem}.json").read_text(encoding="utf-8"))


def test_an_infrastructure_error_is_retried_and_the_input_it_may_have_cost_is_charged(
    one_pdf, tmp_path
):
    # The free count is asked again after a dropped connection, not the end of the run.
    client = _client(text="<p>x</p>", fail=["InternalServerError", "APITimeoutError"], count_fail=1)
    chatbot.record_arms(
        one_pdf,
        tmp_path / "a",
        arms=[OPUS],
        max_usd=20,
        client=client,
        runs=1,
        say=print,
        sleep=lambda _s: None,
    )
    meta = _meta(tmp_path / "a", OPUS)
    assert meta["status"] == "ok" and meta["attempts"] == ["InternalServerError", "APITimeoutError"]
    reply = (1000 * 4.00 + 2000 * 20.00) / 1e6
    assert meta["cost_usd"] == pytest.approx(reply + 2 * 1000 * 4.00 / 1e6)
    assert meta["cost_estimated"] is True

    # A count that cannot be made (an input too large) is that job's crash, on record; the
    # next job still runs.
    too_large = httpx.Response(413, request=httpx.Request("POST", "https://x"))
    broken = _client(count_error=anthropic.APIStatusError("x", response=too_large, body=None))
    chatbot.record_arms(one_pdf, tmp_path / "b", arms=[OPUS], max_usd=20, client=broken, say=print)
    runs = [_meta(tmp_path / "b", OPUS, f"book__page.run{n}") for n in (1, 2)]
    assert [m["status"] for m in runs] == ["crashed", "crashed"]
    assert broken.messages.calls == 0


def test_a_run_the_cap_cannot_hold_is_refused_before_any_call(one_pdf, tmp_path):
    client = _client()  # 1,000 input tokens: worst case 1000 * 4 + 64,000 * 20 = $1.284
    summary = chatbot.record_arms(
        one_pdf, tmp_path / "o", arms=[OPUS], max_usd=1.0, client=client, say=print
    )
    assert client.messages.calls == 0 and len(summary["refused_by_cap"]) == 2
    assert list((tmp_path / "o" / OPUS.id).glob("*.json")) == []

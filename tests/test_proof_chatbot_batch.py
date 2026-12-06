"""The chatbot arms and the figure judge as Message Batches: the same request, half the price.

No network: the Messages client is a scripted stand-in with the batch calls."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest

from readablestem.proof import chatbot, chatbot_batch
from readablestem.proof.chatbot_batch import record_arms_batch

OPUS = chatbot.ARM_BY_ID["chatbot-opus-purdue"]
HAIKU = chatbot.ARM_BY_ID["chatbot-haiku-purdue"]
HTML = "```html\n<h2>Speed</h2>\n```"


def message(model: str, text: str = HTML, stop: str = "end_turn") -> Any:
    usage = SimpleNamespace(
        input_tokens=1000,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
        output_tokens=2000,
        output_tokens_details=SimpleNamespace(thinking_tokens=500),
        iterations=None,
    )
    blocks = [SimpleNamespace(type="text", text=text)]
    return SimpleNamespace(content=blocks, stop_reason=stop, usage=usage, model=model)


class Messages:
    def __init__(self, fate: list[str] | None = None, text: str = HTML) -> None:
        self.fate = fate or []  # per request, in order: "ok" | an error type | "expired"
        self.text = text
        self.created: list[list[dict[str, Any]]] = []
        self.counted: list[dict[str, Any]] = []
        self.batches = SimpleNamespace(
            create=self._create, retrieve=self._retrieve, results=self._results, cancel=None
        )

    def count_tokens(self, **kwargs: Any) -> Any:
        self.counted.append(kwargs)
        return SimpleNamespace(input_tokens=1000)

    def stream(self, **_kw: Any) -> Any:
        raise AssertionError("a batch run never streams")

    def _create(self, requests: list[dict[str, Any]]) -> Any:
        self.created.append(requests)
        return SimpleNamespace(id=f"msgbatch_{len(self.created)}")

    def _retrieve(self, batch_id: str) -> Any:
        counts = SimpleNamespace(succeeded=0, errored=0, expired=0)
        return SimpleNamespace(processing_status="ended", request_counts=counts)

    def _results(self, batch_id: str) -> list[Any]:
        out = []
        for entry in self.created[int(batch_id.split("_")[1]) - 1]:
            fate = self.fate.pop(0) if self.fate else "ok"
            if fate == "ok":
                result = SimpleNamespace(
                    type="succeeded", message=message(entry["params"]["model"], self.text)
                )
            elif fate == "expired":
                result = SimpleNamespace(type="expired")
            else:
                error = SimpleNamespace(error=SimpleNamespace(type=fate))
                result = SimpleNamespace(type="errored", error=error)
            out.append(SimpleNamespace(custom_id=entry["custom_id"], result=result))
        return out


def client(**kw: Any) -> Any:
    return SimpleNamespace(messages=Messages(**kw))


@pytest.fixture
def one_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(chatbot, "page_pngs", lambda _p: [b"png-1", b"png-2"])
    monkeypatch.setattr(chatbot_batch, "page_pngs", lambda _p: [b"png-1", b"png-2"])
    path = tmp_path / "book__page.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "A short test page about velocity.")
        doc.save(path)
    return {"book/page": path}


def meta(out: Path, arm: chatbot.ChatArm, stem: str = "book__page.run1") -> dict:
    return json.loads((out / arm.id / f"{stem}.json").read_text(encoding="utf-8"))


def test_a_recorded_job_is_not_sent_and_the_cap_refuses_what_it_cannot_hold(one_pdf, tmp_path):
    c = client()
    done = tmp_path / OPUS.id
    done.mkdir()
    (done / "book__page.run1.json").write_text("{}")
    record_arms_batch(one_pdf, tmp_path, arms=[OPUS], max_usd=5, client=c, runs=1, say=print)
    assert c.messages.created == []
    tiny = record_arms_batch(
        one_pdf, tmp_path / "b", arms=[OPUS], max_usd=0.001, client=c, runs=1, say=print
    )
    assert tiny["refused_by_cap"] == [f"{OPUS.id}/book__page.run1"] and c.messages.created == []

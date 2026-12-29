"""AnthropicVisionClient against a scripted HTTP transport (no network, no key).

The real `anthropic` SDK builds and parses everything; only the bytes on the wire are
scripted (an `httpx2.MockTransport`), so these tests check the request the client sends and
the outcome it reads from each kind of answer.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Literal

import anthropic
import httpx2
import pytest
from pydantic import BaseModel, Field

from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded, InMemorySpendGuard, JobBudget
from readablestem.models import anthropic_client, base
from readablestem.models.anthropic_client import (
    AnthropicVisionClient,
)
from readablestem.models.base import VisionRequest, rate_gate
from readablestem.models.openai_client import PNG_SIGNATURE
from readablestem.models.pricing import (
    ANTHROPIC_MODELS,
    THINKING_ALLOWANCE_TOKENS,
    cost_usd,
    estimate_max_cost_usd,
    reservation_usd,
)

PNG = PNG_SIGNATURE + b"tiny test image"
INSTRUCTIONS = "Transcribe the equation in the image as LaTeX."
SECRET = "SECRET-DOCUMENT-TEXT"
SONNET, OPUS = "claude-sonnet-5-6", "claude-opus-5-6"


class Out(BaseModel):
    latex: str
    confidence: float = Field(ge=0, le=1)


OK_TEXT = '{"latex": "x^2", "confidence": 0.9}'


def make_settings(**kw: Any) -> Settings:
    kw.setdefault("model_provider", "anthropic")
    kw.setdefault("anthropic_api_key", "sk-ant-test")
    kw.setdefault("model_max_retries", 0)
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def make_budget(cap: float = 1.0, max_calls: int = 100) -> JobBudget:
    return JobBudget(guard=InMemorySpendGuard(cap_usd=cap), max_usd=cap, max_calls=max_calls)


def make_request(**kw: Any) -> VisionRequest:
    fields: dict[str, Any] = {
        "step": "equation",
        "model": SONNET,
        "prompt_version": "equation-test",
        "instructions": INSTRUCTIONS,
        "images": [PNG],
    }
    fields.update(kw)
    return VisionRequest(**fields)


def usage_block(
    input_tokens: int = 200, read: int = 600, write: int = 200, output: int = 50, **extra: Any
) -> dict[str, Any]:
    return {
        "input_tokens": input_tokens,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": write,
        "output_tokens": output,
        **extra,
    }


def message_body(
    *,
    text: str | None = OK_TEXT,
    stop_reason: str = "end_turn",
    stop_details: dict[str, Any] | None = None,
    usage: dict[str, Any] | None = None,
    model: str = SONNET,
    content: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A Messages API body as the server sends it."""
    blocks: list[dict[str, Any]] = [{"type": "thinking", "thinking": "", "signature": "sig"}]
    if text is not None:
        blocks.append({"type": "text", "text": text})
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content if content is not None else blocks,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "stop_details": stop_details,
        "usage": usage or usage_block(),
    }


def error_body(kind: str = "api_error", message: str = SECRET) -> dict[str, Any]:
    return {"type": "error", "error": {"type": kind, "message": message}}


class Wire:
    """Scripted transport: plays the given answers in order and keeps what was sent."""

    def __init__(self, *answers: httpx2.Response | Exception | dict[str, Any]) -> None:
        self.answers = list(answers)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, dict):
            return httpx2.Response(200, json=answer)
        return answer

    def body(self, index: int = 0) -> dict[str, Any]:
        return json.loads(self.requests[index].content)

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self))


def run(
    wire: Wire,
    request: VisionRequest | None = None,
    schema: type[BaseModel] = Out,
    *,
    settings: Settings | None = None,
    budget: JobBudget | None = None,
):
    client = AnthropicVisionClient(
        settings or make_settings(), budget or make_budget(), http_client=wire.client()
    )
    return client.run(request or make_request(), schema)


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []
    monkeypatch.setattr(anthropic_client, "_sleep", lambda s, _stopped: delays.append(s))
    return delays


# --- the request ----------------------------------------------------------------------


def test_key_is_sent_as_a_bearer_token_and_never_logged(caplog: pytest.LogCaptureFixture):
    wire = Wire(message_body())
    with caplog.at_level(logging.DEBUG):
        run(wire)
    assert wire.requests[0].headers["authorization"] == "Bearer sk-ant-test"
    assert "sk-ant-test" not in caplog.text


def test_a_choice_field_is_sent_with_its_type():
    # What the model reads must not change with an SDK release (SDK 2 leaves this `type` out).
    class Choice(BaseModel):
        side: Literal["left", "right"]

    wire = Wire(message_body(text='{"side": "left"}'))
    run(wire, schema=Choice)
    side = wire.body()["output_config"]["format"]["schema"]["properties"]["side"]
    assert (side["type"], side["enum"]) == ("string", ["left", "right"])


@pytest.mark.parametrize(
    ("model", "step", "effort"),
    [
        (SONNET, "figure", "high"),  # set with the step's model
        (OPUS, "figure", "medium"),  # another model of the step: its role's effort
        (SONNET, "table", "low"),
    ],
)
def test_a_step_is_asked_at_the_effort_set_for_it_or_its_models(model, step, effort):
    models = {"figure": "claude-sonnet-5-6:high"}
    wire = Wire(message_body(model=model))
    run(
        wire,
        make_request(step=step, model=model),
        settings=make_settings(anthropic_step_models=models),
    )
    assert wire.body()["output_config"]["effort"] == effort


# --- the workspace header -------------------------------------------------------------


# --- one cache write per prompt -------------------------------------------------------


def test_calls_sent_together_on_a_cold_prompt_send_one_first_then_the_rest():
    # Each of eight requests sent at once on a prompt the cache does not hold would write it.
    prompt, other = (f"{INSTRUCTIONS} ({uuid.uuid4()})" for _ in range(2))  # never sent before
    other_arrived = threading.Event()
    alone: list[int] = []  # requests on the prompt on the wire while the first was out

    class Wire8(Wire):
        def __call__(self, request: httpx2.Request) -> httpx2.Response:
            system = json.loads(request.content)["system"][0]["text"]
            if system.startswith(other):
                other_arrived.set()
            elif not alone:
                alone.append(0)
                other_arrived.wait(10)  # a different prompt is not held behind this one
                time.sleep(0.3)  # time for any request that was not held to arrive
                alone[0] = (
                    sum(
                        json.loads(r.content)["system"][0]["text"].startswith(prompt)
                        for r in self.requests
                    )
                    + 1
                )
            return super().__call__(request)

    wire = Wire8(message_body())
    client = AnthropicVisionClient(make_settings(), make_budget(), http_client=wire.client())
    with ThreadPoolExecutor(9) as pool:
        sent = [
            pool.submit(client.run, make_request(instructions=text), Out)
            for text in [prompt] * 8 + [other]
        ]
        answers = [future.result()[1].outcome for future in sent]
    assert answers == ["ok"] * 9
    assert other_arrived.is_set()
    assert alone == [1]  # the first went alone, then the seven
    assert len(wire.requests) == 9


# --- structured output with each step's schema ----------------------------------------


def test_invalid_json_or_no_text_is_invalid_output():
    for text in ("not json", '{"latex": "x"}', "", None):
        parsed, call = run(Wire(message_body(text=text)))
        assert parsed is None and call.outcome == "invalid_output", text


# --- stop reasons ---------------------------------------------------------------------


def test_max_tokens_is_invalid_output_with_its_usage_recorded():
    wire = Wire(
        message_body(
            text='{"latex": "x^2", "conf',
            stop_reason="max_tokens",
            usage=usage_block(100, 0, 0, 9000, output_tokens_details={"thinking_tokens": 8500}),
        )
    )
    parsed, call = run(wire)
    assert parsed is None and call.outcome == "invalid_output"
    assert (call.input_tokens, call.output_tokens, call.reasoning_tokens) == (100, 9000, 8500)
    assert call.cost_usd == pytest.approx(cost_usd(SONNET, 100, 0, 9000))


# --- errors, retries, charges ---------------------------------------------------------


@pytest.mark.parametrize("second, outcome", [("end_turn", "ok"), (None, "invalid_output")])
def test_an_answer_that_never_matched_its_schema_is_asked_once_more(no_backoff, second, outcome):
    failed = message_body(text='{"latex": "x', stop_reason="schema_enforcement_failed")
    wire = Wire(failed, message_body(stop_reason=second or "schema_enforcement_failed"))
    budget = make_budget()
    parsed, call = run(wire, budget=budget)
    assert (parsed is not None, call.outcome) == (outcome == "ok", outcome)
    assert len(wire.requests) == 2 and wire.body(0) == wire.body(1)
    # Both answers are billed.
    assert call.output_tokens == 100
    assert budget.spent_usd == pytest.approx(call.cost_usd) and call.cost_usd > 0


def test_rate_limit_is_retried_after_the_wait_the_server_asked_for(no_backoff):
    wire = Wire(
        httpx2.Response(429, json=error_body("rate_limit_error"), headers={"retry-after": "3"}),
        message_body(),
    )
    parsed, call = run(wire, settings=make_settings(model_max_retries=2))
    assert parsed is not None and call.outcome == "ok"
    assert no_backoff == [3.0]
    assert len(wire.requests) == 2
    # The limit is the key's, so another document may be using it: waited out like an outage.
    base._GATES.clear()
    refused = [httpx2.Response(429, json=error_body("rate_limit_error")) for _ in range(5)]
    _, call = run(Wire(*refused, message_body()), settings=make_settings(model_max_retries=2))
    assert call.outcome == "ok" and sum(no_backoff) < 90


def test_a_failing_service_is_waited_out_by_every_request_and_costs_nothing(no_backoff):
    """An overload that lasts seconds: before, three quick tries and the page was given up."""
    down = [httpx2.Response(529, json=error_body("overloaded_error")) for _ in range(2)]
    unreachable = httpx2.ConnectTimeout("no connection made"), httpx2.ConnectError("no route")
    wire = Wire(*down, *unreachable, message_body())
    budget = make_budget()
    _, call = run(wire, settings=make_settings(model_max_retries=2), budget=budget)
    assert call.outcome == "ok" and len(wire.requests) == 5
    assert 10 < sum(no_backoff) < 60
    assert rate_gate("anthropic").remaining() > 0  # the other requests wait too
    once = make_settings(model_max_retries=0)  # but not the question whether it is back
    assert run(Wire(message_body()), settings=once)[1].outcome == "ok"
    assert rate_gate("anthropic").remaining() > 0
    assert budget.spent_usd == pytest.approx(call.cost_usd) and not call.billed_unseen_usd
    # A service that stays down is given up after about a minute.
    base._GATES.clear()
    no_backoff.clear()
    gone = Wire(*(httpx2.Response(500, json=error_body("api_error")) for _ in range(20)))
    _, call = run(gone, settings=make_settings(model_max_retries=2))
    assert call.outcome == "api_error" and 30 < sum(no_backoff) <= 90


def test_a_wait_holds_no_money_and_a_job_stopped_in_it_sends_nothing(monkeypatch):
    guard, waits, at_send = InMemorySpendGuard(cap_usd=1.0), [], []
    budget = JobBudget(guard=guard, max_usd=1.0, max_calls=1, stopped=lambda: len(waits) == 2)

    class Overloaded(Wire):
        def __call__(self, request: httpx2.Request) -> httpx2.Response:
            at_send.append(len(guard._held))
            return super().__call__(request)

    monkeypatch.setattr(anthropic_client, "_sleep", lambda *_: waits.append(len(guard._held)))
    wire = Overloaded(httpx2.Response(529, json=error_body("overloaded_error")))
    run(wire, budget=budget, settings=make_settings(model_max_retries=2))
    assert at_send == [1, 1]  # every send has its hold, the repeated one too
    assert waits[:2] == [0, 0] and not guard._held and budget.spent_usd == 0.0
    assert budget.calls == 0  # nor does it use up the calls the job may make
    # An overload inside an answer that had begun may have been billed, so it counts.
    event = f"event: error\ndata: {json.dumps(error_body('overloaded_error'))}\n\n"
    begun = httpx2.Response(200, text=event, headers={"content-type": "text/event-stream"})
    client = AnthropicVisionClient(
        make_settings(model_max_retries=0), told := make_budget(), http_client=Wire(begun).client()
    )
    _, call = client.run_text(make_request(free_text=True))
    assert (call.outcome, told.calls) == ("api_error", 1)


@pytest.mark.parametrize(
    "status, body",
    [
        (401, error_body("authentication_error")),
        (400, error_body("invalid_request_error", "Your credit balance is too low to access")),
    ],
)
def test_a_refused_key_or_account_is_told_apart(status, body):
    _, call = run(Wire(httpx2.Response(status, json=body)))
    assert call.outcome == "api_error" and call.account_refused


def test_a_timeout_after_sending_is_charged_its_full_reservation():
    budget = make_budget()
    estimate = reservation_usd(
        "equation",
        SONNET,
        estimate_max_cost_usd(SONNET, n_images=1, text_chars=0, max_output_tokens=1024),
    )
    wire = Wire(httpx2.ReadTimeout("slow"))
    parsed, call = run(wire, budget=budget)
    assert (parsed, call.outcome) == (None, "timeout")
    assert call.cost_usd == pytest.approx(estimate)
    assert call.billed_unseen_usd == pytest.approx(estimate)  # marked: no usage came back
    assert budget.spent_usd == pytest.approx(estimate)


def test_a_send_may_take_as_long_as_the_answer_it_may_write():
    """A table asks for up to 16,384 tokens (thinking on top). At 70 tokens a second that is
    over four minutes: a send held to `model_timeout_s` (60 s) times out and falls back."""
    short, table = Wire(message_body()), Wire(message_body())
    run(short, make_request(max_output_tokens=1024))
    run(table, make_request(step="table", max_output_tokens=16384))
    read_s = [w.requests[0].extensions["timeout"]["read"] for w in (short, table)]
    assert read_s[0] < 120  # a short answer keeps a short limit
    assert read_s[1] >= (16384 + 2048) / 70  # the longest answer a table may ask for fits
    # A send that had that whole time and still timed out is not sent again to the same
    # model (the router asks the fallback): the student does not wait it out three times.
    hung = Wire(httpx2.ReadTimeout("slow"))
    _, call = run(
        hung,
        make_request(step="table", max_output_tokens=16384),
        settings=make_settings(model_max_retries=2),
    )
    assert (call.outcome, len(hung.requests)) == ("timeout", 1)


@pytest.mark.timeout(30)  # (without the limit this waits for ever)
def test_a_stream_that_only_pings_ends_at_its_limit_and_a_whole_answer_is_kept(monkeypatch, caplog):
    """The SDK drops pings unseen and each one starts its read timeout again, so only a real
    connection shows whether the limit holds. The answer whose stream stays open after its last
    event is whole: it is not thrown away and not paid for twice. The log says how long each was
    silent. Where no thread can start to keep the limit, the request sent is still charged."""
    monkeypatch.setattr(base, "FIRST_TOKEN_ALLOWANCE_S", 0.0)
    monkeypatch.setattr(anthropic_client, "LONG_SILENCE_S", 0.5)
    events = [{"type": "message_start", "message": message_body(content=[], stop_reason="")}]
    whole = [
        *events,
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "x"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": usage_block()},
        {"type": "message_stop"},
    ]
    streams = [events, whole, events]

    class Pings(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # in chunks, as the provider: cut short, they are an error

        def chunk(self, data: bytes) -> None:
            self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))

        def do_POST(self) -> None:
            self.close_connection = True
            self.rfile.read(int(self.headers["content-length"]))
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("transfer-encoding", "chunked")
            self.end_headers()
            with contextlib.suppress(OSError):  # until the client hangs up
                for event in streams.pop(0):
                    self.chunk(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                while True:
                    self.chunk(b'event: ping\ndata: {"type": "ping"}\n\n')
                    time.sleep(0.05)

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Pings)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    budget = make_budget()
    client = AnthropicVisionClient(
        make_settings(model_timeout_s=1.0, model_max_retries=2),
        budget,
        client=anthropic.Anthropic(
            api_key="sk-ant-test", base_url=f"http://127.0.0.1:{server.server_port}"
        ),
    )
    request = make_request(free_text=True, max_output_tokens=16)
    charge = pytest.approx(client.estimate_usd(request))
    try:
        with caplog.at_level(logging.INFO):
            text, call = client.run_text(request)
            assert (text, call.outcome) == (None, "timeout")
            assert 900 < call.latency_ms < 10_000 and len(streams) == 2  # ended, not sent again
            assert call.cost_usd == call.billed_unseen_usd == charge
            text, call = client.run_text(request)
            assert (text, call.outcome, call.billed_unseen_usd) == ("x", "ok", 0)
        lines = [r.a11y_fields for r in caplog.records if r.getMessage() == "model_call"]
        assert [line["outcome"] for line in lines] == ["timeout", "ok"]
        assert all(line["longest_silence_s"] >= 0.5 for line in lines)

        def no_thread(_timer: threading.Timer) -> None:
            raise RuntimeError("can't start new thread")

        monkeypatch.setattr(threading.Timer, "start", no_thread)
        text, call = client.run_text(request)
        assert (text, call.outcome, call.billed_unseen_usd) == (None, "timeout", charge)
    finally:
        server.shutdown()
        server.server_close()


def test_errors_never_log_the_provider_message(caplog: pytest.LogCaptureFixture, no_backoff):
    wire = Wire(httpx2.Response(500, json=error_body("api_error", SECRET)))
    with caplog.at_level(logging.DEBUG):
        run(wire, settings=make_settings(model_max_retries=1))
    assert SECRET not in caplog.text
    lines = [r for r in caplog.records if r.getMessage() == "model_call"]
    assert lines[0].a11y_fields["status"] == 500
    assert lines[0].a11y_fields["code"] == "api_error"


def test_budget_refusal_sends_nothing():
    wire = Wire(message_body())
    with pytest.raises(BudgetExceeded):
        run(wire, budget=make_budget(cap=1e-9))
    assert wire.requests == []


# --- usage to cost --------------------------------------------------------------------


# --- the reservation is an upper bound ------------------------------------------------


@pytest.mark.parametrize("model", sorted(ANTHROPIC_MODELS))
def test_reservation_covers_the_worst_billable_call(model):
    n_images = 3
    max_output = 1024
    text_chars = 4000
    estimate = estimate_max_cost_usd(
        model, n_images=n_images, text_chars=text_chars, max_output_tokens=max_output
    )
    # The most a call can bill: every image at its largest (4784 tokens at 2576 px, with
    # the tokenizer's 1.35x), instructions plus schema of 3500 tokens, the text at a
    # dense 0.5 token per character, all of it written to the cache, and the output
    # limit (thinking included) used up.
    prompt = 3500 + n_images * 6500 + text_chars // 2
    worst = cost_usd(model, prompt, 0, max_output + THINKING_ALLOWANCE_TOKENS, prompt)
    assert estimate >= worst - 1e-12


@pytest.mark.parametrize(
    ("step", "ordinary", "larger"),
    [("figure", 6144, 18432), ("table", 8192, 16384), ("image_page", 6144, 12288)],
)
def test_a_call_asked_for_more_room_than_its_row_holds_the_row_plus_the_extra_output(
    step, ordinary, larger
):
    """A step's row of the reservation table is sized for the output limit its calls were
    measured at. A call that asks for more (the roomy second ask of a cut-off figure answer,
    a table of more than about 150 cells) holds the row plus the extra output it asks for at the
    model's output price, at most its worst case, so a large table does not hold what a small
    job cannot spare yet its hold covers the output it can write; one at the ordinary limit
    holds the measured row."""
    client = AnthropicVisionClient(make_settings(), make_budget(), http_client=Wire().client())

    def hold(tokens: int) -> float:
        return client.estimate_usd(make_request(step=step, model=OPUS, max_output_tokens=tokens))

    def worst(tokens: int) -> float:
        return estimate_max_cost_usd(OPUS, n_images=1, text_chars=0, max_output_tokens=tokens)

    row = hold(ordinary)
    assert row < hold(larger) <= worst(larger)
    extra = cost_usd(OPUS, 0, 0, larger - ordinary)
    assert hold(larger) == pytest.approx(min(worst(larger), row + extra))

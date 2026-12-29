"""`VisionClient` backed by the Anthropic Messages API with structured outputs.

One `run()` is one logical request (`models.base.VisionClient`): check the request, reserve
its worst-case cost, send it, read the usage, settle the reservation and return the parsed
object with a content-free `ModelCall`.

The accounting:

- Reserve before every send (architecture rule 3), priced on the text that is actually sent. If
  the budget refuses the first reservation, `BudgetExceeded` propagates and nothing leaves the
  machine. A missing API key, an unpriced model or a malformed request is raised before that.
- Retries live here, not in the SDK (its client is built with `max_retries=0`): an SDK retry
  resends the whole billable request under the one reservation. Every resend reserves and settles
  on its own, so it also counts against the job's call cap. What is retried follows the SDK:
  connection errors, timeouts, HTTP 408/409/429/5xx and the `x-should-retry` header, waiting as
  `retry-after` asks up to `MAX_RETRY_AFTER_S`. If the budget refuses a resend, the failed
  outcome is returned instead of raised, so the sends already made stay on record.
- What a send is charged. With a usage block: its real cost. With an HTTP error status, or a
  connection that failed before reaching the provider: $0. With a timeout or a connection that
  broke after the request went out: the full reservation, because the provider may still process
  and bill it. `ModelCall.cost_usd` is the sum of what its sends were charged, so it always equals
  what the budget recorded.
- Outcomes, not exceptions. Provider failures become `ModelCall.outcome` codes, so the router can
  fall back and the step can flag the element. Neither an exception message nor a body is ever
  logged or stored: an API error can quote the request, and the request carries document content.

The requests:

- Official `anthropic` SDK only. Images are base64 `image` content blocks (PNG). The
  step's instructions go in `system` with `cache_control: ephemeral`, the stable prefix the
  prompt cache bills at the cache-read rate from the second request on; the images and the
  fenced document text (`base.sent_context`) come after the breakpoint.
- Structured output: `output_config.format` carries the step's Pydantic schema (through
  `anthropic.transform_schema` (`_request_schema`), the transformation `messages.parse`
  applies), and the reply is checked against the original schema here. That
  is `messages.parse` split in two on purpose: `parse` raises on a cut-off or schema-invalid
  reply and drops the response, but
  such a call is still billed and its usage must be recorded.
- Model rules, from the claude-api reference: no `temperature`, `top_p` or `top_k` (the
  newest models reject non-default values), no assistant prefill, no `tool_choice` (forced
  tool use is rejected, which is why structured outputs carry the schema), no `thinking`
  field: the models cannot turn thinking off, so `output_config.effort`
  (`Settings.anthropic_effort_main` / `_cheap`) is the control. Thinking counts toward
  `max_tokens`, so the client sends the step's output limit plus
  `pricing.THINKING_ALLOWANCE_TOKENS`, and the reservation prices that same limit.
- Refusals: `fallbacks` is not sent, because Anthropic's own retry goes to an earlier model. A
  refused request goes once to the other model of the pair instead (`models.router`).
- Usage: `input_tokens` excludes cached tokens in Anthropic's numbers; `ModelCall.input_tokens`
  is the whole prompt (uncached + cache read + cache write), `cached_input_tokens` the cache
  read, `cache_creation_input_tokens` the write, `output_tokens` everything generated
  (thinking included, as billed) and `reasoning_tokens` the thinking part when reported.
- Outcomes: `stop_reason == "refusal"` is `refused` (`stop_details` is read only then, for
  its category code in the log); `max_tokens` (or a full context window) is
  `invalid_output`; `schema_enforcement_failed` (a billed answer that
  does not match its schema) is sent once more to the same model and is then
  `invalid_output`; `RateLimitError`, a status of 500 or more (529 overloaded included),
  `APIConnectionError` and other API errors are `api_error`, `APITimeoutError` is
  `timeout` (`api_error` when no connection was made in `CONNECT_LIMIT_S`: nothing was sent);
  a 400 (`BadRequestError`) is `api_error` and not retried.
- Free-text mode (`run_text`, `VisionRequest.free_text`): no output format; `thinking` is
  adaptive at the request's effort; `max_tokens` is exactly `max_output_tokens` (the limit
  measured on recorded answers counts thinking, so no allowance is added, and the reservation
  prices that same limit); the answer is read from a stream, as the prototype that recorded the
  page reader's answers did, so a long answer is not one request that must finish inside a read
  timeout. The whole answer has the same limit (`_AnswerLimit`), also while only pings arrive.
  A stop at `max_tokens` is the outcome "cut_off" with the text so far kept. With
  `strict_picture_size`, a picture the provider would shrink is refused (`transformations:
  {oversized_image: error}` on the image block) and that 400 is the outcome "oversized_image"
  with the size the provider named (`ModelCall.picture_limit`), unbilled: the caller re-renders
  once.
- `VisionRequest.image_detail` has no Claude counterpart and is not sent. (It is part of the
  question's key, `models.question`.)
- `ANTHROPIC_WORKSPACE_ID`, when set, is sent as the `anthropic-workspace-id` header on
  every request (an organisation-level key is refused without it).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import logging
import random
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final, cast

import anthropic
import httpx2
from pydantic import BaseModel, ValidationError

from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded, JobBudget, Reservation
from readablestem.core.types import ModelCall, Outcome
from readablestem.models.base import (
    CONNECT_LIMIT_S,
    INITIAL_RETRY_DELAY_S,
    MAX_RETRY_AFTER_S,
    MAX_RETRY_DELAY_S,
    OVERLOADED,
    RETRYABLE_STATUSES,
    WORKSPACE_HEADER,
    SendReply,
    T,
    VisionRequest,
    never_connected,
    next_send,
    rate_gate,
    resend_after_timeout,
    send_timeout_s,
    sent_context,
    sent_system,
)
from readablestem.models.pricing import (
    BATCH_DISCOUNT,
    cost_usd,
    estimate_max_cost_usd,
    output_token_limit,
    reservation_usd,
)
from readablestem.observability.logging import log_fields

log = logging.getLogger(__name__)

PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
IMAGE_MEDIA_TYPE: Final = "image/png"

# One cache write per prompt. A prompt-cache entry can be read only once the first response that
# writes it has begun (prompt caching, "concurrent-request timing"), so requests sent together on
# a prefix the cache does not hold each write it, at the write price. So a prefix (the model and
# the system text) not sent in the last `CACHE_WARM_S` goes first, alone; the requests on it that
# come meanwhile wait for its first streamed event (a structured request: for its reply), at
# most `CACHE_LEAD_WAIT_S`, then go. What is sent does not change, only when.
CACHE_WARM_S: Final = 240.0  # under the 5 minutes an ephemeral entry lives after its last use
CACHE_LEAD_WAIT_S: Final = 30.0

# Provider error codes are short identifiers ("rate_limit_error"). Anything else is logged as
# "other", so a log line can never carry free text.
_SAFE_CODE: Final = re.compile(r"[a-z0-9_.\-]{1,64}")
# Transport errors raised before the request reached the provider. Any other broken connection may
# have happened after it was received, so it is charged as if billed.
_NOT_SENT_ERRORS: Final = frozenset({"ConnectError", "ConnectTimeout", "PoolTimeout"})

# stop_reason values that mean the reply is a complete answer.
_FINISHED: Final = frozenset({"end_turn", "stop_sequence"})
# Cut off: by `max_tokens` (thinking included) or by the context window.
_CUT_OFF: Final = frozenset({"max_tokens", "model_context_window_exceeded"})
# The answer cannot match its schema (HTTP 200, billed, the content cut
# short or empty). The request is valid, so the same model is asked once more.
_SCHEMA_FAILED: Final = "schema_enforcement_failed"


@dataclass(frozen=True)
class Usage:
    """Token counts from one response (zeros when the provider reported none)."""

    input_tokens: int = 0  # the whole prompt: uncached + cache read + cache write
    cached_input_tokens: int = 0  # cache read
    cache_creation_input_tokens: int = 0  # cache write
    output_tokens: int = 0  # thinking included
    reasoning_tokens: int = 0  # the thinking part of output_tokens, when reported


@dataclass(frozen=True)
class _Reply(SendReply):
    """What one send to the provider produced. Content-free apart from `parsed`."""

    parsed: Any = None
    usage: Usage = field(default_factory=Usage)
    served_by: str | None = None  # the model that answered, when it is not the one asked
    picture_limit: list[int] | None = None  # the size a refused oversized picture should be
    longest_silence_s: float | None = None  # of a streamed answer, from its opening to its end


@dataclass
class _Prefix:
    """One prefix's state in `_CacheGate`."""

    sent_at: float | None = None  # when a request on it last went out with the cache written
    lead: threading.Event | None = None  # the first request in flight; set when it lets go
    lead_since: float = 0.0


class _CacheGate:
    """Holds the requests on a cold prefix behind the first one (`CACHE_WARM_S`). One for the
    process, like `rate_gate`: the cache is the organisation's, not a job's. Its lock is held
    only to read and change the table, never while a request is out."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._prefixes: dict[tuple[str, str], _Prefix] = {}

    def enter(self, key: tuple[str, str]) -> Callable[[bool], None] | None:
        """Wait until a request on prefix `key` may go. The first request on a cold prefix gets
        the function that lets the others go, told whether the cache was written (call it once
        the reply has begun; again is harmless); every other request gets None."""
        with self._lock:
            now = self._clock()
            prefix = self._prefixes.setdefault(key, _Prefix())
            lead = prefix.lead
            if lead is not None and now - prefix.lead_since < CACHE_LEAD_WAIT_S:
                until = prefix.lead_since + CACHE_LEAD_WAIT_S
            elif prefix.sent_at is not None and now - prefix.sent_at < CACHE_WARM_S:
                prefix.sent_at = now  # a read keeps the entry alive
                return None
            elif lead is not None:
                return None  # the first has taken too long: the others go
            else:
                event = prefix.lead = threading.Event()
                prefix.lead_since = now
                return lambda written: self._release(key, event, written)
        lead.wait(max(0.0, until - self._clock()))  # the first replied, failed or took too long
        return None

    def _release(self, key: tuple[str, str], event: threading.Event, written: bool) -> None:
        with self._lock:
            prefix = self._prefixes[key]
            if prefix.lead is event:
                prefix.lead = None
                if written:
                    prefix.sent_at = self._clock()
        event.set()


_CACHE_GATE = _CacheGate()


# A streamed answer silent for this long is worth a line in production, also when it went well.
LONG_SILENCE_S = 30.0


class _AnswerLimit:
    """Ends a streamed answer that is not whole after `seconds`, whatever the stream does.

    The thread that reads the stream cannot do it: it waits inside the SDK, which drops pings
    unseen, and its read timeout starts again with each one. So a timer shuts the connection
    down, and the reader, woken by that, sees a broken stream and lets go of the connection
    itself. Shut down and not closed: closing a socket another thread reads does not wake that
    thread, and frees the descriptor's number for the next connection while it is still being
    read. The connection carries this answer alone (HTTP/1.1; the SDK's client has HTTP/2 off).

    An answer read to its end gives its connection back by `Response.close`, perhaps to another
    call. That takes the lock too: the timer is either too late and does nothing, or has shut the
    connection down before, and the pool drops a connection that has ended."""

    def __init__(self, response: httpx2.Response, seconds: float) -> None:
        self.passed = False
        self._response = response
        self._give_back = response.close
        response.close = self._close
        self._lock = threading.Lock()
        self._left = False
        self._timer = threading.Timer(max(0.0, seconds), self._end)
        self._timer.daemon = True

    def __enter__(self) -> _AnswerLimit:
        try:
            self._timer.start()
        except RuntimeError:  # the process can start no thread
            self._end()  # now, not never: the request is sent, and is charged as one cut off
        return self

    def __exit__(self, *_: object) -> None:
        with self._lock:
            self._left = True
        self._timer.cancel()
        # The response, this and the timer refer to each other: untied, the request and its picture
        # are freed with the call, not at some later collection.
        del self._response.close
        del self._response, self._give_back

    def _close(self) -> None:
        with self._lock:
            self._left = True
        self._give_back()

    def _end(self) -> None:
        with self._lock:
            if self._left:
                return
            self.passed = True
            stream = self._response.extensions.get("network_stream")
            sock = stream.get_extra_info("socket") if stream is not None else None
            if sock is not None:
                with contextlib.suppress(OSError):  # the other side was faster
                    # (`SSLSocket.shutdown` would also drop the TLS state under the reader)
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)


class AnthropicVisionClient:
    """`VisionClient` for the Anthropic Messages API.

    Build one per job: it charges every send to that job's `budget`. `client` lets tests
    inject an `anthropic.Anthropic`; without it the SDK client is created on first use from
    `settings.require_anthropic_key()` (so constructing this object never needs a key), with
    the workspace header when `settings.anthropic_workspace_id` is set. `http_client` is
    passed to that SDK client (tests give it a scripted transport).
    """

    def __init__(
        self,
        settings: Settings,
        budget: JobBudget,
        *,
        client: anthropic.Anthropic | None = None,
        http_client: httpx2.Client | None = None,
    ) -> None:
        self._settings = settings
        self._budget = budget
        self._given_client = client
        self._http_client = http_client
        self._sdk: anthropic.Anthropic | None = None
        self._sdk_lock = threading.Lock()

    def run(
        self, request: VisionRequest, schema: type[T], *, is_fallback: bool = False
    ) -> tuple[T | None, ModelCall]:
        """Send one request. See `models.base.VisionClient.run` for the contract.

        Raises (before anything is reserved or sent): `ValueError` for a malformed request,
        `config.ConfigError` without an API key, `pricing.UnknownModelError` for an unpriced
        model. Raises `BudgetExceeded` when the first reservation is refused (nothing is
        sent). The returned `ModelCall` covers every send this call made.
        """
        if request.free_text:
            raise ValueError("a free-text request is sent with run_text")
        parsed, call = self._run(request, schema, is_fallback)
        return cast("T | None", parsed), call

    def run_text(
        self, request: VisionRequest, *, is_fallback: bool = False
    ) -> tuple[str | None, ModelCall]:
        """Send one free-text request (`models.base.TextClient`): the text of the answer, or
        None unless the outcome is "ok" or "cut_off" (then the text so far, possibly empty).
        Raises as `run` does, and `ValueError` for a request that is not `free_text`."""
        if not request.free_text:
            raise ValueError("run_text needs a request with free_text set")
        parsed, call = self._run(request, None, is_fallback)
        return cast("str | None", parsed), call

    def _run(
        self, request: VisionRequest, schema: type[BaseModel] | None, is_fallback: bool
    ) -> tuple[Any, ModelCall]:
        context = self._context_of(request)
        content = _user_content(request, context)
        sdk = self._client()
        estimate = self.estimate_usd(request)
        system = request.instructions if request.free_text else self._system_text(request)
        prefix = (request.model, hashlib.sha256(system.encode()).hexdigest())
        first = _CACHE_GATE.enter(prefix)  # the first request on a cold prompt goes alone
        try:
            return self._run_sending(request, schema, is_fallback, sdk, content, estimate, first)
        finally:
            if first is not None:  # (after a reply this changes nothing)
                first(False)  # it failed before a reply: the others go

    def _run_sending(
        self,
        request: VisionRequest,
        schema: type[BaseModel] | None,
        is_fallback: bool,
        sdk: anthropic.Anthropic,
        content: list[dict[str, Any]],
        estimate: float,
        first: Callable[[bool], None] | None,
    ) -> tuple[Any, ModelCall]:
        """`_run` once the cache gate let the request go. `first`: what lets the requests
        waiting behind this one go, called as its first reply begins."""
        started = time.perf_counter()
        gate = rate_gate()
        gate.wait()  # refused or failing anywhere in this process: wait out the pause
        reservation = self._budget.reserve(estimate)  # BudgetExceeded: nothing was sent
        replies: list[_Reply] = []
        charged = 0.0
        unseen = 0.0  # the part of `charged` that is the reservation, not a cost
        while True:
            reply, charge = self._send(
                sdk, request, schema, content, reservation, estimate, first=first
            )
            if first is not None:
                first(reply.usage.input_tokens > 0)  # an answered request wrote the cache
                first = None
            replies.append(reply)
            charged += charge
            if reply.billed_unseen:
                unseen += charge
            delay = next_send(
                gate,
                reply,
                sends=len(replies),
                delay_s=_retry_delay_s(len(replies), reply.retry_after_s),
                max_retries=self._settings.model_max_retries,
            )
            if reply.code == _SCHEMA_FAILED:
                once = [r.code for r in replies].count(_SCHEMA_FAILED) == 1
                delay = _retry_delay_s(len(replies), None) if once else None
            if delay is None:
                break
            try:
                reservation = self._budget.reserve(estimate)
            except BudgetExceeded as exc:
                log_fields(
                    log,
                    logging.INFO,
                    "model_call_retry_skipped",
                    step=request.step,
                    model=request.model,
                    budget_scope=exc.scope,
                )
                break
            _log_retry(request, reply, sends=len(replies), delay_s=delay)
            try:
                _sleep(delay)
            except BaseException:
                self._budget.settle(reservation, 0.0)
                raise
        last = replies[-1]
        usage = _total(r.usage for r in replies)
        call = ModelCall(
            step=request.step,
            model=request.model,
            prompt_version=request.prompt_version,
            input_tokens=usage.input_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            cache_creation_input_tokens=usage.cache_creation_input_tokens,
            output_tokens=usage.output_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            cost_usd=charged,
            latency_ms=round((time.perf_counter() - started) * 1000),
            is_fallback=is_fallback,
            outcome=last.outcome,
            billed_unseen_usd=unseen,
            account_refused=last.account_refused,
            served_by=last.served_by,
        )
        if last.outcome == "oversized_image":
            call = call.model_copy(update={"picture_limit": last.picture_limit})
        silences = [r.longest_silence_s for r in replies if r.longest_silence_s is not None]
        _log_call(call, last, sends=len(replies), longest_silence_s=max(silences, default=None))
        return last.parsed, call

    @property
    def settings(self) -> Settings:
        """The settings this client sends with."""
        return self._settings

    def sdk_client(self) -> anthropic.Anthropic:
        """The SDK client this object sends with (built on first use)."""
        return self._client()

    def batch_params(self, request: VisionRequest, schema: type[T]) -> dict[str, Any]:
        """The Messages parameters of `request` for one entry of a Message Batch: what `run`
        would send. Raises
        `ValueError` for a malformed request, as `run` does."""
        context = self._context_of(request)
        return self._params(request, schema, _user_content(request, context))

    def worst_case_usd(self, request: VisionRequest) -> float:
        """The most `request` can cost: its images and text at their largest and the whole
        output limit (`pricing.estimate_max_cost_usd`)."""
        context = self._context_of(request)
        return estimate_max_cost_usd(
            request.model,
            n_images=len(request.images),
            text_chars=len(context or "") + len(request.lead_in or ""),
            max_output_tokens=request.max_output_tokens,
            images=request.images,
            output_includes_thinking=request.free_text,
        )

    def estimate_usd(self, request: VisionRequest) -> float:
        """What a send of `request` holds before it goes: the worst case, or the measured
        size of the step on that model when that is less (`pricing.reservation_usd`)."""
        return reservation_usd(
            request.step,
            request.model,
            self.worst_case_usd(request),
            request.max_output_tokens,
        )

    def batch_estimate_usd(self, request: VisionRequest) -> float:
        """The reservation of `request` at the Batches price."""
        return BATCH_DISCOUNT * self.estimate_usd(request)

    def read_batch_message(
        self, request: VisionRequest, schema: type[T], message: Any
    ) -> tuple[T | None, ModelCall]:
        """The parsed answer and the `ModelCall` for a message a batch returned. The call's
        cost is at list price (what `run` would have recorded); the batch bills
        `BATCH_DISCOUNT` of it, and the caller settles its reservation at that."""
        reply = self._read_message(request, schema, message)
        call = ModelCall(
            step=request.step,
            model=request.model,
            prompt_version=request.prompt_version,
            input_tokens=reply.usage.input_tokens,
            cached_input_tokens=reply.usage.cached_input_tokens,
            cache_creation_input_tokens=reply.usage.cache_creation_input_tokens,
            output_tokens=reply.usage.output_tokens,
            reasoning_tokens=reply.usage.reasoning_tokens,
            cost_usd=_charge(request.model, reply, 0.0),
            outcome=reply.outcome,
            served_by=reply.served_by,
        )
        return cast("T | None", reply.parsed), call

    def _client(self) -> anthropic.Anthropic:
        """The SDK client with this app's timeout, created once. Retries are done in run()."""
        with self._sdk_lock:
            if self._sdk is None:
                base = self._given_client
                if base is None:
                    base = build_sdk(self._settings, http_client=self._http_client)
                self._sdk = base.with_options(
                    timeout=_timeouts(self._settings.model_timeout_s),
                    max_retries=0,
                )
            return self._sdk

    def _send(
        self,
        sdk: anthropic.Anthropic,
        request: VisionRequest,
        schema: type[BaseModel] | None,
        content: list[dict[str, Any]],
        reservation: Reservation,
        estimate: float,
        *,
        first: Callable[[bool], None] | None = None,
    ) -> tuple[_Reply, float]:
        """One HTTP exchange under `reservation`, settled before returning (with the charge).
        `first`: called with True as a streamed answer's first event arrives (`_CacheGate`)."""
        try:
            reply = self._exchange(sdk, request, schema, content, first=first)
        except BaseException:
            # Not a provider failure (those are mapped to outcomes): a bug or an interrupt.
            self._budget.settle(reservation, 0.0)
            raise
        charge = _charge(request.model, reply, estimate)
        self._budget.settle(reservation, charge)
        if charge > estimate:
            # The reservation is meant to be an upper bound; if it is not, the estimate in
            # models/pricing.py needs widening.
            log_fields(
                log,
                logging.WARNING,
                "model_call_over_reservation",
                step=request.step,
                model=request.model,
                prompt_version=request.prompt_version,
                estimate_usd=round(estimate, 6),
                actual_usd=round(charge, 6),
            )
        return reply, charge

    def _exchange(
        self,
        sdk: anthropic.Anthropic,
        request: VisionRequest,
        schema: type[BaseModel] | None,
        content: list[dict[str, Any]],
        *,
        first: Callable[[bool], None] | None = None,
    ) -> _Reply:
        """Send the request and classify what came back. Never raises for provider errors."""
        params = self._params(request, schema, content)
        # A send waits for the answer it may write (`send_timeout_s`); thinking is inside the
        # `max_tokens` sent, so the allowance is counted there.
        timeout_s = send_timeout_s(
            self._settings.model_timeout_s,
            params["max_tokens"],
            own_s=request.timeout_s,
        )
        if schema is None:  # a free-text request sets its own timeout (`_exchange_text`)
            return self._exchange_text(sdk, request, params, first=first)
        if timeout_s > self._settings.model_timeout_s:
            sdk = sdk.with_options(timeout=_timeouts(timeout_s), max_retries=0)
        try:
            raw = sdk.messages.with_raw_response.create(**params)
        except anthropic.AnthropicError as exc:
            reply = _error_reply(exc)
            if reply.outcome == "timeout" and not resend_after_timeout(
                timeout_s, self._settings.model_timeout_s
            ):
                reply = replace(reply, retryable=False)
            return reply

        http_response = _read(raw, "http_response")
        status = _read(http_response, "status_code")
        body: object = None
        if http_response is not None:  # None only for a duck-typed SDK with no HTTP layer
            try:
                body = http_response.json()
            except ValueError:
                return _Reply("api_error", error="NonJSONBody", status=status)
            if not _is_message_body(body):
                kind = _read(body, "error", "type") if isinstance(body, Mapping) else None
                return _Reply(
                    "api_error", error="UnexpectedBody", status=status, code=_safe_code(kind)
                )
        try:
            message = raw.parse()
        except anthropic.AnthropicError as exc:
            return _error_reply(exc)
        except (ValueError, AttributeError, TypeError) as exc:
            # A JSON object whose blocks the SDK cannot walk: malformed provider output.
            return _Reply("api_error", error=type(exc).__name__, status=status)
        return self._read_message(request, schema, message)

    def _exchange_text(
        self,
        sdk: anthropic.Anthropic,
        request: VisionRequest,
        params: dict[str, Any],
        *,
        first: Callable[[bool], None] | None = None,
    ) -> _Reply:
        """A free-text request, read from a stream. Never raises for provider errors."""
        timeout_s = send_timeout_s(
            self._settings.model_timeout_s,
            params["max_tokens"],
            own_s=request.timeout_s,
        )
        # The SDK's timeout is per read, so it stops a stream that goes quiet. The same number is
        # also the whole answer's limit, for a stream that keeps sending without coming to an end.
        sdk = sdk.with_options(timeout=_timeouts(timeout_s), max_retries=0)
        deadline = time.monotonic() + timeout_s
        manager = sdk.messages.stream(**params)  # builds the request only: a bad keyword raises
        message: Any = None  # the whole answer
        limit: _AnswerLimit | None = None
        silence: float | None = None
        try:
            with (
                manager as stream,
                _AnswerLimit(stream.response, deadline - time.monotonic()) as limit,
            ):
                last = time.monotonic()
                try:
                    for event in stream:
                        if first is not None:  # the answer has begun: the cache is written
                            first(True)
                            first = None
                        now = time.monotonic()
                        silence = max(silence or 0.0, now - last)
                        last = now
                        if event.type == "message_stop":
                            message = _read(event, "message")
                finally:  # (the silence a stalled answer ends in counts as well)
                    silence = max(silence or 0.0, time.monotonic() - last)
                if message is None and not limit.passed:
                    try:
                        message = stream.get_final_message()
                    except (ValueError, AttributeError, TypeError) as exc:
                        return _Reply("api_error", error=type(exc).__name__)
        except anthropic.AnthropicError as exc:
            # (an answer that is whole counts, also when its connection broke right after it)
            if message is None and not (limit is not None and limit.passed):
                picture = _oversized_reply(exc, request)
                if picture is not None:
                    return picture
                reply = _error_reply(exc)
                if reply.outcome == "timeout" and not resend_after_timeout(
                    timeout_s, self._settings.model_timeout_s
                ):
                    reply = replace(reply, retryable=False)
                return replace(reply, longest_silence_s=silence)
        if message is None:
            # Ending the stream stops the answer; what was written so far is billed and not seen.
            # A resend would take as long again.
            return _Reply(
                "timeout",
                error="StreamDeadline",
                retryable=False,
                billed_unseen=True,
                longest_silence_s=silence,
            )
        return replace(self._read_message(request, None, message), longest_silence_s=silence)

    def _params(
        self,
        request: VisionRequest,
        schema: type[BaseModel] | None,
        content: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """The Messages request for `request`, with only what every Claude model accepts."""
        if schema is None:
            return {
                "model": request.model,
                "max_tokens": request.max_output_tokens,
                "system": [
                    {
                        "type": "text",
                        "text": request.instructions,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                "messages": [{"role": "user", "content": content}],
                "thinking": {"type": "adaptive"},
                "output_config": {
                    "effort": self._settings.anthropic_effort_for(
                        request.step, request.model, request.effort
                    )
                },
            }
        return {
            "model": request.model,
            "max_tokens": output_token_limit(request.max_output_tokens),
            "system": [
                {
                    "type": "text",
                    "text": self._system_text(request),
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [{"role": "user", "content": content}],
            "output_config": {
                "effort": self._settings.anthropic_effort_for(
                    request.step, request.model, request.effort
                ),
                "format": {"type": "json_schema", "schema": _request_schema(schema)},
            },
        }

    def _context_of(self, request: VisionRequest) -> str | None:
        """The user text of `request`: fenced document text, or (free text) the text as given."""
        if request.free_text:
            return request.context_text or None
        return self._context(request.context_text, request.context_limit)

    def _context(self, text: str | None, limit: int | None = None) -> str | None:
        """The fenced document text for the user message. With
        `Settings.anthropic_notice_in_system` the fixed notice is not repeated here: it is
        in the cached system block (`_system_text`)."""
        return sent_context(text, limit, notice_in_system=self._settings.anthropic_notice_in_system)

    def _system_text(self, request: VisionRequest) -> str:
        """The instructions, and with `anthropic_notice_in_system` the untrusted-text notice
        after them. It is added to every request, with document text or without, so the
        cached prefix is the same for both."""
        return sent_system(
            request.instructions, notice_in_system=self._settings.anthropic_notice_in_system
        )

    def _read_message(
        self, request: VisionRequest, schema: type[BaseModel] | None, message: Any
    ) -> _Reply:
        usage = _usage(message)
        served = _read(message, "model")
        # Compared as plain strings: a request answered by its own model gets back the id it
        # sent. An answer that names another model is never taken as made by the model asked.
        served_by = served if isinstance(served, str) and served != request.model else None
        stop = _read(message, "stop_reason")
        if stop == "refusal":
            # stop_details is meaningful only here; the category is a short code.
            category = _read(message, "stop_details", "category")
            return _Reply(
                "refused",
                usage=usage,
                code=_safe_code(category),
                served_by=served_by,
            )
        if stop == "max_tokens" and schema is None:
            # A free-text answer that ran into its limit: its text so far is kept.
            return _Reply(
                "cut_off",
                parsed=_answer_text(message),
                usage=usage,
                code=stop,
                served_by=served_by,
            )
        if stop in _CUT_OFF or stop == _SCHEMA_FAILED:
            return _Reply("invalid_output", usage=usage, code=stop, served_by=served_by)
        if stop not in _FINISHED:
            # pause_turn, tool_use or nothing: not a finished answer to this request.
            return _Reply(
                "api_error",
                usage=usage,
                error="UnexpectedStopReason",
                code=_safe_code(stop),
                served_by=served_by,
            )
        text = _answer_text(message)
        if not text:
            return _Reply("invalid_output", usage=usage, served_by=served_by)
        if schema is None:
            return _Reply("ok", parsed=text, usage=usage, served_by=served_by)
        try:
            parsed = schema.model_validate_json(text)
        except ValidationError as exc:
            return _Reply(
                "invalid_output",
                usage=usage,
                error=type(exc).__name__,
                served_by=served_by,
            )
        return _Reply("ok", parsed=parsed, usage=usage, served_by=served_by)


def build_sdk(
    settings: Settings, *, http_client: httpx2.Client | None = None
) -> anthropic.Anthropic:
    """The SDK client: the key from settings (never from the environment), and the
    workspace header when one is configured. Retries are off (the client retries itself)."""
    headers = (
        {WORKSPACE_HEADER: settings.anthropic_workspace_id}
        if settings.anthropic_workspace_id
        else None
    )
    return anthropic.Anthropic(
        api_key=settings.require_anthropic_key(),
        default_headers=headers,
        max_retries=0,
        http_client=http_client,
    )


def _timeouts(seconds: float) -> anthropic.Timeout:
    """`seconds` for each wait of a send, and at most `CONNECT_LIMIT_S` for its connection."""
    return anthropic.Timeout(seconds, connect=min(seconds, CONNECT_LIMIT_S))


def _request_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema of `schema` as every measured request has sent it. SDK 2 leaves out the
    `type` beside an `enum`, which says the same in other bytes; it is put back, so that an SDK
    release does not change what the model reads."""

    def typed(node: Any) -> Any:
        if isinstance(node, list):
            return [typed(item) for item in node]
        if not isinstance(node, dict):
            return node
        out = {key: typed(value) for key, value in node.items()}
        choices = out.get("enum")
        if isinstance(choices, list) and all(isinstance(choice, str) for choice in choices):
            out = {"type": "string", **out}
        return out

    return cast("dict[str, Any]", typed(anthropic.transform_schema(schema)))


def _status_is_retryable(
    status: int, headers: Mapping[str, str], retry_after: float | None
) -> bool:
    """The SDK's rule: obey x-should-retry, else retry 408/409/429/5xx."""
    if retry_after is not None and retry_after > MAX_RETRY_AFTER_S:
        return False
    should_retry = headers.get("x-should-retry")
    if should_retry in ("true", "false"):
        return should_retry == "true"
    return status in RETRYABLE_STATUSES or status >= 500


def _retry_after_s(headers: Mapping[str, str]) -> float | None:
    """Seconds from `retry-after-ms` or a numeric `retry-after`; None if absent or a date."""
    for name, divisor in (("retry-after-ms", 1000.0), ("retry-after", 1.0)):
        value = headers.get(name)
        if value is None:
            continue
        try:
            return float(value) / divisor
        except ValueError:
            continue
    return None


def _retry_delay_s(sends: int, retry_after: float | None) -> float:
    """Wait before resend number `sends` (1 for the first retry)."""
    if retry_after is not None and 0 < retry_after <= MAX_RETRY_AFTER_S:
        return retry_after
    backoff = min(INITIAL_RETRY_DELAY_S * 2 ** (sends - 1), MAX_RETRY_DELAY_S)
    return backoff * (1 - 0.25 * random.random())


def _sleep(seconds: float) -> None:
    """The backoff wait. A module function so tests can skip the waiting."""
    time.sleep(seconds)


def _user_content(request: VisionRequest, context: str | None) -> list[dict[str, Any]]:
    """The user message: images first, then the fenced document text when there is any. A
    free-text request has its lead-in line before the first image, its pictures marked to be
    refused rather than shrunk when it asks for that, and its text as given.

    Raises ValueError for requests that could only fail at the provider (no input at all,
    an image that is not PNG).
    """
    if not request.images and not context:
        raise ValueError("a vision request needs at least one image or context text")
    content: list[dict[str, Any]] = []
    if request.free_text and request.lead_in:
        content.append({"type": "text", "text": request.lead_in})
    for index, png in enumerate(request.images):
        if not png.startswith(PNG_SIGNATURE):
            raise ValueError(f"image {index} is not PNG data")
        block: dict[str, Any] = {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": IMAGE_MEDIA_TYPE,
                "data": base64.standard_b64encode(png).decode("ascii"),
            },
        }
        if request.strict_picture_size:
            block["transformations"] = {"oversized_image": "error"}
        content.append(block)
    if context:
        content.append({"type": "text", "text": context})
    return content


def _read(obj: object, *path: str) -> Any:
    """`obj.a.b` for SDK objects or `obj["a"]["b"]` for raw JSON; None when absent.

    One reader for both shapes lets the raw-body fallback reuse the same classification.
    """
    for name in path:
        if obj is None:
            return None
        obj = obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)
    return obj


def _count(value: object) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _safe_code(code: object) -> str | None:
    if code is None or code == "":
        return None
    return code if isinstance(code, str) and _SAFE_CODE.fullmatch(code) else "other"


def _answer_text(message: Any) -> str:
    """The text of the answer: every text block after the last `fallback` marker (a block
    from a declined model before it is not the answer), thinking blocks skipped."""
    parts: list[str] = []
    for block in _read(message, "content") or []:
        kind = _read(block, "type")
        if kind == "text":
            text = _read(block, "text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts).strip()


def _is_message_body(body: object) -> bool:
    """A JSON object shaped like a Messages API response (it has a `content` list)."""
    return isinstance(body, Mapping) and isinstance(body.get("content"), list)


def _usage(message: Any) -> Usage:
    usage = _read(message, "usage")
    if usage is None:
        return Usage()
    uncached = _count(_read(usage, "input_tokens"))
    read = _count(_read(usage, "cache_read_input_tokens"))
    write = _count(_read(usage, "cache_creation_input_tokens"))
    return Usage(
        input_tokens=uncached + read + write,
        cached_input_tokens=read,
        cache_creation_input_tokens=write,
        output_tokens=_count(_read(usage, "output_tokens")),
        reasoning_tokens=_count(_read(usage, "output_tokens_details", "thinking_tokens")),
    )


def _add(a: Usage, b: Usage) -> Usage:
    return Usage(
        a.input_tokens + b.input_tokens,
        a.cached_input_tokens + b.cached_input_tokens,
        a.cache_creation_input_tokens + b.cache_creation_input_tokens,
        a.output_tokens + b.output_tokens,
        a.reasoning_tokens + b.reasoning_tokens,
    )


def _total(usages: Iterable[Usage]) -> Usage:
    total = Usage()
    for usage in usages:
        total = _add(total, usage)
    return total


def _charge(model: str, reply: _Reply, estimate: float) -> float:
    """What one send costs the budget: its usage, or the reservation if billed unseen."""
    if reply.billed_unseen:
        return estimate
    usage = reply.usage
    return cost_usd(
        model,
        usage.input_tokens,
        usage.cached_input_tokens,
        usage.output_tokens,
        usage.cache_creation_input_tokens,
    )


def exception_outcome(exc: anthropic.AnthropicError) -> Outcome:
    """Category for an SDK exception. Order matters: APITimeoutError is a connection error."""
    if isinstance(exc, anthropic.APITimeoutError) and not never_connected(exc):
        return "timeout"
    # APIConnectionError, RateLimitError, InternalServerError (500, 529), BadRequestError and
    # every other APIStatusError: the request did not produce a usable response.
    return "api_error"


def _error_reply(exc: anthropic.AnthropicError) -> _Reply:
    """Classify an SDK exception: outcome, whether to resend, whether it may be billed."""
    retryable = False
    retry_after: float | None = None
    if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
        retryable = True
    elif isinstance(exc, anthropic.APIStatusError):
        headers = exc.response.headers
        retry_after = _retry_after_s(headers)
        retryable = _status_is_retryable(exc.status_code, headers, retry_after)
        # (an overload can also come inside an answer that had begun, under a 200)
        retryable = retryable or getattr(exc, "type", None) == OVERLOADED
    no_credit = "credit balance is too low" in str(getattr(exc, "message", "") or "").lower()
    return _Reply(
        exception_outcome(exc),
        error=type(exc).__name__,
        status=getattr(exc, "status_code", None),
        # (an account out of credit gets an ordinary 400: only its words say so)
        code="no_credit" if no_credit else _safe_code(getattr(exc, "type", None)),
        retryable=retryable,
        retry_after_s=retry_after,
        billed_unseen=_may_have_reached_provider(exc),
    )


# The provider's refusal of a picture it would shrink (`oversized_image: "error"`) names the
# largest size that fits: "... scale the image to at most 1688x2184 ..." (measured with the free
# token counter, 2026-12-09, four sizes). Only a 400 that says so is that refusal; any other
# 400 is an ordinary error (a picture over the byte limit says so in other words, and
# shrinking it by a tenth would not cure it).
_AT_MOST_SIZE = re.compile(r"at most\s+(\d{2,5})\s*(?:x|\u00d7|by)\s*(\d{2,5})", re.IGNORECASE)


def named_picture_size(message: str) -> list[int] | None:
    """The size an "oversized image" refusal names as the largest that fits ("at most
    <width> x <height>"; the last such pair), or None when the message names none."""
    pairs = _AT_MOST_SIZE.findall(message)
    return [int(pairs[-1][0]), int(pairs[-1][1])] if pairs else None


def _oversized_reply(exc: anthropic.AnthropicError, request: VisionRequest) -> _Reply | None:
    """The "oversized_image" reply when `exc` is the provider's refusal of a picture it
    would have shrunk (a 400 on a request that asked for that, whose message names "at most
    W x H"), else None. The message is read here and never kept or logged: only the size it
    names is."""
    if not request.strict_picture_size or not isinstance(exc, anthropic.BadRequestError):
        return None
    message = str(getattr(exc, "message", "") or "").lower()
    named = named_picture_size(message)
    if named is None:
        return None
    return _Reply(
        "oversized_image",
        error=type(exc).__name__,
        status=getattr(exc, "status_code", None),
        picture_limit=named,
    )


def _may_have_reached_provider(exc: anthropic.AnthropicError) -> bool:
    """True for a connection failure or timeout that can happen after the request was sent."""
    if not isinstance(exc, anthropic.APIConnectionError):
        return False
    return type(exc.__cause__).__name__ not in _NOT_SENT_ERRORS


def _log_retry(request: VisionRequest, reply: _Reply, *, sends: int, delay_s: float) -> None:
    """One line per resend, category codes only (see `_log_call`)."""
    log_fields(
        log,
        logging.INFO,
        "model_call_retry",
        step=request.step,
        model=request.model,
        prompt_version=request.prompt_version,
        sends=sends,
        outcome=reply.outcome,
        error=reply.error,
        status=reply.status,
        code=reply.code,
        delay_s=round(delay_s, 3),
    )


def _log_call(
    call: ModelCall, reply: _Reply, *, sends: int, longest_silence_s: float | None
) -> None:
    """One line per call, numbers and category codes only. The longest silence is a
    streamed answer's: the SDK shows no pings, so a silence with pings counts whole.
    A call that went well is logged at INFO when it was silent for `LONG_SILENCE_S`."""
    long_silence = longest_silence_s is not None and longest_silence_s >= LONG_SILENCE_S
    level = logging.INFO if long_silence else logging.DEBUG
    log_fields(
        log,
        level if call.outcome == "ok" else logging.WARNING,
        "model_call",
        step=call.step,
        model=call.model,
        provider="anthropic",
        prompt_version=call.prompt_version,
        outcome=call.outcome,
        fallback=call.is_fallback,
        sends=sends,
        input_tokens=call.input_tokens,
        cached_input_tokens=call.cached_input_tokens,
        cache_creation_input_tokens=call.cache_creation_input_tokens,
        output_tokens=call.output_tokens,
        reasoning_tokens=call.reasoning_tokens,
        cost_usd=round(call.cost_usd, 6),
        latency_ms=call.latency_ms,
        longest_silence_s=None if longest_silence_s is None else round(longest_silence_s, 1),
        error=reply.error,
        status=reply.status,
        code=reply.code,
        served_by=reply.served_by,
    )

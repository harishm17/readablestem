"""Deterministic offline `VisionClient` for tests, CI and local runs without a key.

Responses are chosen by, in order: an exact entry for (step, sha256 of the first image),
then a per-step responder function, then a per-step default. Every call is recorded (with
the request) so tests can assert what would have been sent. Costs are computed from fake
token counts so budget code is exercised.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from readablestem.core.budget import JobBudget
from readablestem.core.types import ModelCall, Outcome
from readablestem.models.base import T, VisionRequest
from readablestem.models.pricing import cost_usd, estimate_max_cost_usd, png_size
from readablestem.models.verifier import Verifier


def image_key(png: bytes) -> str:
    return hashlib.sha256(png).hexdigest()


Responder = Callable[[VisionRequest], dict | None]
TextResponder = Callable[[VisionRequest], str | None]


@dataclass
class FakeVisionClient:
    by_image: dict[tuple[str, str], dict | None] = field(default_factory=dict)
    responders: dict[str, Responder] = field(default_factory=dict)
    defaults: dict[str, dict | None] = field(default_factory=dict)
    # Force an outcome for a model (e.g. {"gpt-6.1-sol": "api_error"}) to test fallback.
    fail_models: dict[str, Outcome] = field(default_factory=dict)
    # Answers a request for a model with another one, as Anthropic does when its safeguards
    # refuse the first: {"main": "other"} records `served_by="other"` on that model's calls.
    serve_as: dict[str, str] = field(default_factory=dict)
    budget: JobBudget | None = None
    input_tokens: int = 800
    output_tokens: int = 60
    requests: list[VisionRequest] = field(default_factory=list)
    # The job's second automated check, as on the real client (`verifier.verifier_of`).
    verifier: Verifier | None = None
    # Free-text answers (`run_text`), chosen like the others: by (step, first image), then a
    # responder, then a default.
    text_by_image: dict[tuple[str, str], str | None] = field(default_factory=dict)
    text_responders: dict[str, TextResponder] = field(default_factory=dict)
    text_defaults: dict[str, str | None] = field(default_factory=dict)
    # Force the outcome of a step's free-text answers: "cut_off" returns the text as cut.
    text_outcomes: dict[str, Outcome] = field(default_factory=dict)
    # Free text: a picture wider or taller than this (width, height) is refused as the
    # provider refuses one it would shrink (outcome "oversized_image", this size named),
    # when the request asked for that (`strict_picture_size`).
    largest_picture: tuple[int, int] | None = None

    def run(
        self, request: VisionRequest, schema: type[T], *, is_fallback: bool = False
    ) -> tuple[T | None, ModelCall]:
        if request.free_text:  # as the real clients: a free-text request goes through run_text
            raise ValueError("a free-text request is sent with run_text")
        reservation = None
        if self.budget is not None:
            estimate = estimate_max_cost_usd(
                request.model,
                n_images=len(request.images),
                text_chars=len(request.context_text or ""),
                max_output_tokens=request.max_output_tokens,
            )
            reservation = self.budget.reserve(estimate)  # may raise BudgetExceeded
        self.requests.append(request)
        call = ModelCall(
            step=request.step,
            model=request.model,
            prompt_version=request.prompt_version,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cost_usd=cost_usd(request.model, self.input_tokens, 0, self.output_tokens),
            latency_ms=1,
            is_fallback=is_fallback,
            served_by=self.serve_as.get(request.model),
        )
        if self.budget is not None and reservation is not None:
            self.budget.settle(reservation, call.cost_usd)
        if request.model in self.fail_models:
            call.outcome = self.fail_models[request.model]
            return None, call
        payload = self._payload(request)
        if payload is None:
            call.outcome = "refused"
            return None, call
        try:
            return schema.model_validate(payload), call
        except ValidationError:
            call.outcome = "invalid_output"
            return None, call

    def _payload(self, request: VisionRequest) -> dict | None:
        if request.images:
            key = (request.step, image_key(request.images[0]))
            if key in self.by_image:
                return self.by_image[key]
        if request.step in self.responders:
            return self.responders[request.step](request)
        return self.defaults.get(request.step)

    def run_text(
        self, request: VisionRequest, *, is_fallback: bool = False
    ) -> tuple[str | None, ModelCall]:
        """The free-text counterpart of `run`: the text answer, or None for no answer."""
        if not request.free_text:
            raise ValueError("run_text needs a request with free_text set")
        reservation = None
        if self.budget is not None:
            estimate = estimate_max_cost_usd(
                request.model,
                n_images=len(request.images),
                text_chars=len(request.context_text or "") + len(request.lead_in or ""),
                max_output_tokens=request.max_output_tokens,
                output_includes_thinking=True,
            )
            reservation = self.budget.reserve(estimate)  # may raise BudgetExceeded
        self.requests.append(request)
        call = ModelCall(
            step=request.step,
            model=request.model,
            prompt_version=request.prompt_version,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cost_usd=cost_usd(request.model, self.input_tokens, 0, self.output_tokens),
            latency_ms=1,
            is_fallback=is_fallback,
            served_by=self.serve_as.get(request.model),
        )
        if self.largest_picture is not None and request.strict_picture_size:
            for png in request.images:
                size = png_size(png)
                if size and (
                    size[0] > self.largest_picture[0] or size[1] > self.largest_picture[1]
                ):
                    call.outcome = "oversized_image"
                    call.picture_limit = list(self.largest_picture)
                    call.input_tokens = call.output_tokens = 0
                    call.cost_usd = 0.0  # a refusal at the provider is not billed
                    if self.budget is not None and reservation is not None:
                        self.budget.settle(reservation, 0.0)
                    return None, call
        if self.budget is not None and reservation is not None:
            self.budget.settle(reservation, call.cost_usd)
        if request.model in self.fail_models:
            call.outcome = self.fail_models[request.model]
            return None, call
        text = self._text(request)
        if text is None:
            call.outcome = "refused"
            return None, call
        forced = self.text_outcomes.get(request.step)
        if forced == "cut_off":
            call.outcome = "cut_off"
        elif forced is not None:
            call.outcome = forced
            return None, call
        return text, call

    def _text(self, request: VisionRequest) -> str | None:
        if request.images:
            key = (request.step, image_key(request.images[0]))
            if key in self.text_by_image:
                return self.text_by_image[key]
        if request.step in self.text_responders:
            return self.text_responders[request.step](request)
        return self.text_defaults.get(request.step)

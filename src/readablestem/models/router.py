"""Model fallback: when one model fails, try the other one once.

The two models cover each other (`Settings.fallback_for`), so an outage, a refusal or a
malformed answer on one model does not cost the user a fix. Exactly one fallback attempt:
resending after transient errors is the client's job (`settings.model_max_retries`, each
resend reserved and charged on its own), and a chain of fallbacks would multiply spend on
inputs that no model can handle.

Every attempt is returned as a `ModelCall`, numbered in order (`attempt` 1, then 2 for the
fallback, which also has `is_fallback=True`), so cost and outcome reporting sees the full
picture. One `ModelCall` can cover several sends to the same model (the client's retries);
its cost is what all of them were charged.

Budget: `BudgetExceeded` from the first reservation propagates unchanged (nothing was
sent). If the first call went out and the fallback's reservation is refused, the router
raises `FallbackBudgetExceeded` instead. It is a `BudgetExceeded` with the same `scope`,
and it carries the calls already made (and paid for) in `.calls`. Callers catching
`BudgetExceeded` can recover them with `calls_made(exc)` and keep the cost on the `Fix`.
"""

from __future__ import annotations

import dataclasses
import logging

from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import ModelCall
from readablestem.models.base import T, VisionClient, VisionRequest
from readablestem.models.pricing import output_token_limit

log = logging.getLogger(__name__)

RETRYABLE = {"api_error", "timeout", "invalid_output", "refused"}
# What sends a whole-page step to the other model: a refusal or a service error. A page
# answer that is not valid ran into its output limit, and the step has its own way to ask
# again for that (`page_witness` splits the page).
PAGE_RETRYABLE = frozenset({"api_error", "timeout", "refused"})


class FallbackBudgetExceeded(BudgetExceeded):
    """The fallback call's reservation was refused after earlier calls were made.

    `calls` holds those earlier calls (with their real cost) so they are not lost.
    """

    def __init__(self, cause: BudgetExceeded, calls: list[ModelCall]) -> None:
        super().__init__(cause.scope, str(cause))
        self.calls = list(calls)


def calls_made(exc: BudgetExceeded) -> list[ModelCall]:
    """Calls already made when `exc` was raised: empty unless the fallback was refused."""
    return list(exc.calls) if isinstance(exc, FallbackBudgetExceeded) else []


def call_with_fallback(
    client: VisionClient,
    request: VisionRequest,
    schema: type[T],
    *,
    settings: Settings,
    retry_on: frozenset[str] | set[str] = RETRYABLE,
    asks_again_if_cut_off: bool = False,
) -> tuple[T | None, list[ModelCall]]:
    """Try request.model; on an outcome in `retry_on` (RETRYABLE) try
    settings.fallback_for[model] once.

    Returns the parsed result (or None) and every attempt's ModelCall. BudgetExceeded from
    the first reservation propagates unchanged; if the fallback reservation is refused, a
    `FallbackBudgetExceeded` (a BudgetExceeded) carrying the first call is raised instead.
    A model with no configured fallback gets one attempt.

    `asks_again_if_cut_off`: the caller asks again its own way when the answer stopped at its
    output limit (`figure_step.describe`, with the short prompt), so a cut-off answer is not
    sent to the other model as well. Every other step keeps the fallback for it: there the
    other model, at its own effort, may think less and finish.

    A free-text request (`VisionRequest.free_text`) is refused with a `ValueError`: it has no
    schema, and the page reader (the only caller that sends one) answers a failed read by
    giving the page to the image-page path, not by asking a second model.
    """
    if request.free_text:
        raise ValueError("a free-text request is sent with run_text, not call_with_fallback")
    parsed, first = client.run(request, schema)
    calls = [_numbered(first, 1)]
    fallback_model = settings.fallback_for.get(request.model)
    cut = asks_again_if_cut_off and cut_off(first, request)
    if first.outcome not in retry_on or fallback_model is None or cut:
        return parsed, calls

    log.info(
        "model fallback: step=%s from=%s to=%s outcome=%s",
        request.step,
        request.model,
        fallback_model,
        first.outcome,
    )
    fallback_request = dataclasses.replace(request, model=fallback_model)
    try:
        parsed, second = client.run(fallback_request, schema, is_fallback=True)
    except BudgetExceeded as exc:
        raise FallbackBudgetExceeded(exc, calls) from exc
    calls.append(_numbered(second, 2))
    return parsed, calls


def cut_off(call: ModelCall, request: VisionRequest) -> bool:
    """The call's answer was not valid because it stopped at its output limit."""
    return call.outcome == "invalid_output" and call.output_tokens >= output_token_limit(
        call.model, request.max_output_tokens
    )


def _numbered(call: ModelCall, attempt: int) -> ModelCall:
    return call if call.attempt == attempt else call.model_copy(update={"attempt": attempt})

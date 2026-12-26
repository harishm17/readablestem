"""Model layer: everything that talks to a vision model.

- `base`: the contract (`VisionRequest`, `VisionClient`, `fence_untrusted`)
- `openai_client`: `OpenAIVisionClient` (Responses API, spend reservation, outcomes)
- `anthropic_client`: `AnthropicVisionClient` (Messages API, same contract and accounting)
- `fake`: `FakeVisionClient` (deterministic, offline)
- `router`: `call_with_fallback` (main model, then the other one once)
- `pricing`, `prompts`: prices and versioned prompt text

`make_vision_client` is the one place that picks the real or the offline client, so the
web app, the CLI and the eval harness build clients the same way. The OpenAI SDK is
imported only when a real client is built: importing this package for its types stays
cheap and needs no key.
"""

from __future__ import annotations

import copy
import re

from readablestem.config import Settings
from readablestem.core.budget import JobBudget
from readablestem.models.base import VisionClient, VisionRequest, fence_untrusted
from readablestem.models.fake import FakeVisionClient
from readablestem.models.router import (
    RETRYABLE,
    FallbackBudgetExceeded,
    call_with_fallback,
    calls_made,
)

__all__ = [
    "OFFLINE_DEFAULTS",
    "RETRYABLE",
    "FakeVisionClient",
    "FallbackBudgetExceeded",
    "VisionClient",
    "VisionRequest",
    "call_with_fallback",
    "calls_made",
    "fence_untrusted",
    "make_live_client",
    "make_vision_client",
]

# What the offline client answers for each step. Every offline fix lands on the review screen
# rather than passing as a real answer: an equation's confidence is under its bar, and a figure
# is marked unsure. A table has no confidence: its one placeholder cell is not
# the PDF's words, so the table step's checks make it a decision too. Steps without an
# entry (e.g. "judge") come back "refused".
OFFLINE_DEFAULTS: dict[str, dict | None] = {  # same shape as FakeVisionClient.defaults
    "equation": {"is_equation": True, "latex": "x", "confidence": 0.5},
    "figure": {
        "figure_type": "other",
        "decorative": False,
        "alt": "Figure (offline placeholder)",
        "confidence": 0.5,
    },
    "table": {
        "is_data_table": True,
        "caption": "",
        "rows": [
            {
                "cells": [
                    {
                        "text": "Table (offline placeholder)",
                        "latex": "",
                        "header": "col",
                        "row_span": 1,
                        "col_span": 1,
                    }
                ]
            }
        ],
    },
}
# The fields of a figure's first answer, outside an exam (`figure_step.FigureLongOutput`).
_OFFLINE_LONG_FIGURE = {
    "long_description": "",
    "long_description_unsure": True,
    "table": None,
    "values_printed": False,
    "colour_only": False,
}


def _offline_figure(defaults: dict[str, dict | None]):
    """The offline figure answer: the default, plus the first answer's fields when that is
    what was asked (not an exam, nor the alt text alone)."""

    def answer(request: VisionRequest) -> dict | None:
        base = defaults.get("figure")
        if base is None or "exam" in request.prompt_version or "alt" in request.prompt_version:
            return base
        return {**base, **_OFFLINE_LONG_FIGURE}

    return answer


def _offline_page(request: VisionRequest) -> str | None:
    """The offline page reader's answer: each numbered line of the page's own text as a paragraph
    that cites it, so that a page of text goes through as one that was read. None (a refusal) for
    a page with no text: nothing here can read a picture."""
    lines = re.findall(r"^(L\d+) (.*\S)", request.context_text or "", re.M)
    if not lines:
        return None
    said = "".join(f'<p data-src="{number}">{text}</p>' for number, text in lines)
    return f'<page_html>{said}</page_html><page_report>{{"left_out": []}}</page_report>'


def make_vision_client(
    settings: Settings, budget: JobBudget, *, fake: bool = False
) -> VisionClient:
    """The client for one job, charging `budget`.

    `fake=True` gives an offline `FakeVisionClient` with `OFFLINE_DEFAULTS` that still
    reserves and settles against `budget`, so spend limits behave as they would for real.
    Otherwise the client of `settings.model_provider`: an `OpenAIVisionClient` or an
    `AnthropicVisionClient`; it reads the API key on its first call, not here.
    """
    if fake:
        defaults = copy.deepcopy(OFFLINE_DEFAULTS)
        return FakeVisionClient(
            defaults=defaults,
            responders={"figure": _offline_figure(defaults)},
            text_responders={"page_reader": _offline_page},
            budget=budget,
        )
    if settings.model_provider == "anthropic":
        from readablestem.models.anthropic_client import AnthropicVisionClient

        return AnthropicVisionClient(settings, budget)
    from readablestem.models.openai_client import OpenAIVisionClient

    return OpenAIVisionClient(settings, budget)


def make_live_client(settings: Settings, budget: JobBudget) -> VisionClient:
    """The real client of `settings.model_provider` for an eval or CLI run.

    Unlike `make_vision_client` this checks the provider's API key now, so a run fails
    before any work rather than on its first call (`config.ConfigError`).
    """
    settings.require_provider_key()
    if settings.model_provider == "anthropic":
        from readablestem.models.anthropic_client import AnthropicVisionClient

        return AnthropicVisionClient(settings, budget)
    from readablestem.models.openai_client import OpenAIVisionClient

    return OpenAIVisionClient(settings, budget)

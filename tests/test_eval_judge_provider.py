"""Who judges: the figure judge and the invented-content judge on OpenAI or Claude (offline).

The Claude client is the real `AnthropicVisionClient` on a scripted transport where the
request on the wire matters; elsewhere a stub records how the judge was built.
"""

from __future__ import annotations

from readablestem.eval import judge
from test_eval_support import (
    settings,
)

OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"


# ------------------------------------------------------------------ the settings


def test_claude_run_is_judged_by_opus_whatever_its_own_main_model_is():
    for main_model in (OPUS, SONNET):
        run = judge.judge_settings(
            settings(
                model_provider="anthropic",
                anthropic_api_key="sk-ant-test",
                anthropic_main_model=main_model,
                anthropic_cheap_model=SONNET if main_model == OPUS else "claude-haiku-5-5",
            )
        )
        assert (run.model_provider, run.main_model) == ("anthropic", OPUS)
        # the judge never changes model inside a call
        assert run.anthropic_refusal_fallback is False

"""Which model judges the figures."""

from __future__ import annotations

from readablestem.eval import judge
from test_eval_support import (
    settings,
)

OPUS, SONNET = "claude-opus-5-6", "claude-sonnet-5-6"


def test_a_run_is_judged_by_opus_whatever_its_own_main_model_is():
    for main_model in (OPUS, SONNET):
        run = judge.judge_settings(
            settings(
                anthropic_main_model=main_model,
                anthropic_cheap_model=SONNET if main_model == OPUS else OPUS,
            )
        )
        assert run.main_model == OPUS

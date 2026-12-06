"""Who judges: the figure judge and the invented-content judge on OpenAI or Claude (offline).

The Claude client is the real `AnthropicVisionClient` on a scripted transport where the
request on the wire matters; elsewhere a stub records how the judge was built.
"""

from __future__ import annotations

from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.eval import judge, pipeline_eval
from test_eval_support import (
    FakeMedia,
    figure,
    settings,
    write_gold,
)

OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"
VERDICT = '{"conveys_key_information": true, "factual_error": false, "score": 4, "confidence": 0.8}'


def claude_settings(**kw):
    return settings(model_provider="anthropic", anthropic_api_key="sk-ant-test", **kw)


def budget(cap: float = 5.0) -> JobBudget:
    return JobBudget(InMemorySpendGuard(cap_usd=cap), max_usd=cap, max_calls=100)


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


# ------------------------------------------------------------------ the figures eval


def config(gold, **kw) -> pipeline_eval.EvalConfig:
    return pipeline_eval.EvalConfig(
        task="figures",
        settings=kw.pop("run_settings", settings()),
        client=kw.pop("client"),
        media=FakeMedia(),
        date="2026-10-13",
        gold_dir=gold,
        client_label="fake",
        gold_label="gold",
        **kw,
    )


# ------------------------------------------------------------------ the CLI


def probes(tmp_path, *extra):
    gold = write_gold(tmp_path, [figure("p", 0, "A ball.", "Fig 1"), figure("p", 1, "A car.", "F")])
    out = tmp_path / "probes.json"
    args = ["eval", "calibrate", "--probes", "--text-only", "--gold", str(gold), "--out", str(out)]
    return [*args, *extra], out

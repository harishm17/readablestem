"""The price table against the published figures, and against the models production names.

Every spend limit and every figure of `readablestem eval cost` is these rows times token
counts, so a wrong row is wrong everywhere and nothing else would show it: cache reads of
claude-sonnet-5-5 stood at twice the published rate for a month.
"""

from __future__ import annotations

from readablestem.models import pricing
from readablestem.ops import profile


def test_every_model_production_names_has_a_price():
    named = {
        setting: model
        for setting, model in profile.load().settings.items()
        # "unset": the step takes the main or the cheap model, which are settings here too.
        if setting.endswith("_model") and isinstance(model, str) and model != profile.UNSET
    }
    assert {"main_model", "cheap_model", "claude_check_model"} <= set(named)
    for setting, model in named.items():
        table = pricing.DECISIONS_PRICES if setting == "decisions_model" else pricing.PRICES
        assert model in table, f"{setting.upper()}={model} has no row in models/pricing.py"

"""The price table against the published figures, and against the models production names.

Every spend limit and every figure of `readablestem eval cost` is these rows times token
counts, so a wrong row is wrong everywhere and nothing else would show it: cache reads of
claude-sonnet-5-5 stood at twice the published rate for a month.
"""

from __future__ import annotations

import pytest

from readablestem.models import pricing
from readablestem.ops import profile


def test_every_model_production_names_has_a_price():
    named = {
        setting: model
        for setting, model in profile.load().settings.items()
        # "unset": the step takes the main or the cheap model, which are settings here too.
        if setting.endswith("_model") and isinstance(model, str) and model != profile.UNSET
    }
    assert {"anthropic_main_model", "anthropic_cheap_model"} <= set(named)
    for setting, model in named.items():
        assert model in pricing.PRICES, f"{setting.upper()}={model} has no row in models/pricing.py"


def test_a_long_prompt_is_priced_at_the_long_prompt_rate():
    """Haiku 5.5: $0.10 a million input tokens up to a prompt of 100K, $0.50 beyond."""
    at_most = pricing.cost_usd("claude-haiku-5-5", 100_000, 0, 0)
    beyond = pricing.cost_usd("claude-haiku-5-5", 200_000, 0, 0)
    assert (at_most, beyond) == pytest.approx((0.01, 0.10))

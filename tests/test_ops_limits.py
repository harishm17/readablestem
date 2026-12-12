"""Spend limits that fit the model provider: defaults, production refusal, launch-check."""

from __future__ import annotations

import pytest

from readablestem.config import ConfigError, Settings
from readablestem.ops import limits

PROD = {
    "env": "prod",
    "daily_spend_cap_usd": 10,
    "per_user_daily_page_quota": 300,
    "session_secret": "x" * 40,
    "google_client_id": "id",
    "google_client_secret": "secret",
    "cron_token": "t" * 40,
    "contact_email": "a@example.org",
    "base_url": "https://example.org",
    "database_url": "postgresql+psycopg://u:p@h/db",
    "openai_api_key": "sk-o",
    "anthropic_api_key": "sk-a",
}


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def test_affordable_concurrency_follows_the_money_that_is_left():
    claude = settings(model_provider="anthropic")
    largest = limits.largest_reservation_usd(claude)
    assert limits.affordable_concurrency(claude, budget_usd=None) == 8  # nothing to hold it to
    assert limits.affordable_concurrency(claude, budget_usd=10.0, daily_left_usd=None) == 8
    assert limits.affordable_concurrency(claude, budget_usd=10.0, daily_left_usd=3 * largest) == 3
    assert limits.affordable_concurrency(claude, budget_usd=2.5 * largest) == 2
    assert limits.affordable_concurrency(claude, budget_usd=0.01) == 1  # never fewer than one
    assert limits.affordable_concurrency(claude, budget_usd=0.0) == 1
    four = settings(model_provider="anthropic", model_concurrency=4)
    assert limits.affordable_concurrency(four, budget_usd=10.0) == 4
    # long descriptions on do not cost a one-page job on Claude any of its seven at $1.00:
    # the roomy retry of a cut-off figure answer holds its own worst case only if it happens
    described = settings(model_provider="anthropic", feature_long_descriptions=True)
    assert limits.affordable_concurrency(described, budget_usd=1.0) == 7


def test_openai_page_cap_on_claude_is_refused_in_production():
    s = settings(**{**PROD, "model_provider": "anthropic", "max_usd_per_page": 0.02})
    with pytest.raises(ConfigError, match=r"spend limits: MAX_USD_PER_PAGE \$0.02"):
        s.check_production()
    settings(**{**PROD, "model_provider": "anthropic"}).check_production()


def test_a_daily_cap_below_the_calls_held_at_once_is_refused_in_production():
    s = settings(**{**PROD, "model_provider": "anthropic", "daily_spend_cap_usd": 0.2})
    with pytest.raises(ConfigError, match="DAILY_SPEND_CAP_USD"):
        s.check_production()
    # the same cap is fine on OpenAI, whose reservations are a tenth of the size
    settings(**{**PROD, "daily_spend_cap_usd": 1.0}).check_production()


def test_a_job_cap_below_one_reservation_for_each_step_at_once_is_refused_when_it_is_set():
    s = settings(**{**PROD, "model_provider": "anthropic", "max_usd_per_job": 0.2})
    with pytest.raises(ConfigError, match="MAX_USD_PER_JOB"):
        s.check_production()
    # the run cap of a command line is refused the same way, before anything is sent
    claude = settings(model_provider="anthropic")
    assert limits.run_cap_problem(claude, 0.2, claude.model_concurrency)
    assert limits.run_cap_problem(claude, 0.2, 1) is None

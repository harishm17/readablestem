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
    "contact_email": "a@example.org",
    "base_url": "https://example.org",
    "database_url": "postgresql+psycopg://u:p@h/db",
    "openai_api_key": "sk-o",
    "anthropic_api_key": "sk-a",
}


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def test_openai_page_cap_on_claude_is_refused_in_production():
    s = settings(**{**PROD, "model_provider": "anthropic", "max_usd_per_page": 0.02})
    with pytest.raises(ConfigError, match=r"spend limits: MAX_USD_PER_PAGE \$0.02"):
        s.check_production()
    settings(**{**PROD, "model_provider": "anthropic"}).check_production()


def test_a_daily_cap_below_one_call_is_refused_in_production():
    s = settings(**{**PROD, "model_provider": "anthropic", "daily_spend_cap_usd": 0.1})
    with pytest.raises(ConfigError, match="DAILY_SPEND_CAP_USD"):
        s.check_production()
    # the same cap is fine on OpenAI, whose reservations are a tenth of the size
    settings(**{**PROD, "model_provider": "openai", "daily_spend_cap_usd": 1.0}).check_production()


def test_a_job_cap_below_one_call_is_refused_when_it_is_set():
    s = settings(**{**PROD, "model_provider": "anthropic", "max_usd_per_job": 0.1})
    with pytest.raises(ConfigError, match="MAX_USD_PER_JOB"):
        s.check_production()
    # the run cap of a command line is refused the same way, before anything is sent
    claude = settings(model_provider="anthropic")
    assert limits.run_cap_problem(claude, 0.05)
    assert limits.run_cap_problem(claude, 0.3) is None

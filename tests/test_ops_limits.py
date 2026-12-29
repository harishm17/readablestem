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
    "anthropic_api_key": "sk-a",
}


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def test_a_page_cap_below_one_call_is_refused_in_production():
    s = settings(**{**PROD, "max_usd_per_page": 0.02})
    with pytest.raises(ConfigError, match=r"spend limits: MAX_USD_PER_PAGE \$0.02"):
        s.check_production()
    settings(**PROD).check_production()


def test_a_daily_cap_below_one_call_is_refused_in_production():
    s = settings(**{**PROD, "daily_spend_cap_usd": 0.1})
    with pytest.raises(ConfigError, match="DAILY_SPEND_CAP_USD"):
        s.check_production()


def test_a_job_cap_below_one_call_is_refused_when_it_is_set():
    s = settings(**{**PROD, "max_usd_per_job": 0.1})
    with pytest.raises(ConfigError, match="MAX_USD_PER_JOB"):
        s.check_production()
    # the run cap of a command line is refused the same way, before anything is sent
    claude = settings()
    assert limits.run_cap_problem(claude, 0.05)
    assert limits.run_cap_problem(claude, 0.3) is None

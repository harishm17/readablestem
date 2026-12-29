"""The Anthropic provider as a whole: settings and the privacy page.

The client itself is in test_models_anthropic_client.py; the CLI part is in
test_eval_cli.py.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from readablestem.config import (
    ConfigError,
    Settings,
)

PROD = {
    "env": "prod",
    "daily_spend_cap_usd": 5,
    "per_user_daily_page_quota": 50,
    "session_secret": "x" * 40,
    "google_client_id": "id",
    "google_client_secret": "secret",
    "contact_email": "a@example.org",
    "base_url": "https://example.org",
    "database_url": "postgresql+psycopg://u:p@h/db",
}


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


# --- settings -------------------------------------------------------------------------


def test_the_key_is_a_secret_and_never_in_the_repr():
    s = settings(anthropic_api_key="sk-ant-secret-value")
    assert "sk-ant-secret-value" not in repr(s) and "sk-ant-secret-value" not in str(s)


def test_production_needs_the_key():
    settings(**PROD, anthropic_api_key="sk-ant").check_production()
    # A blank key is as missing as no key.
    for missing in ({}, {"anthropic_api_key": "  "}):
        with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
            settings(**PROD, **missing).check_production()


def test_a_deployment_that_asks_for_another_provider_does_not_start(tmp_path):
    """MODEL_PROVIDER=openai was a choice until 2026-12: one sentence says what to set."""
    env = {**os.environ, "MODEL_PROVIDER": "openai", "DATABASE_URL": "sqlite://"}
    for command in (["serve", "--port", "0"], ["convert", "a.pdf", "--out", "a.html", "--fake"]):
        (tmp_path / "a.pdf").write_bytes(b"%PDF-1.7")
        done = subprocess.run(
            [sys.executable, "-m", "readablestem.cli.main", *command],
            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
        )  # fmt: skip
        said = (done.stdout + done.stderr).strip()
        assert done.returncode != 0 and "\n" not in said, said
        assert "remove it or set MODEL_PROVIDER=anthropic, and set ANTHROPIC_API_KEY" in said
    for provider in ({}, {"model_provider": "anthropic"}):
        settings(**PROD, **provider, anthropic_api_key="sk-ant").check_production()


# --- privacy page and launch check ------------------------------------------------------


def test_the_privacy_page_names_the_provider_that_receives_the_images(tmp_path):
    from fixtures.web.support import WebEnv

    claude = WebEnv(tmp_path, fake_models=True)
    with claude.running() as client:
        page = client.get("/privacy").text
    assert "Sent to Anthropic's API" in page
    assert "TODO(Harish)" not in page  # the note for Harish is a template comment

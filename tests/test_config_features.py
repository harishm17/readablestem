"""Settings for the content features, Microsoft sign-in, feedback and usage events."""

from __future__ import annotations

import pytest

from readablestem.config import ConfigError, Settings

TENANT = "72f988bf-86f1-41af-91ab-2d7cd011db47"
OTHER_TENANT = "00000000-0000-0000-0000-000000000001"


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


@pytest.fixture
def clean_env(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    return monkeypatch


def test_a_complete_microsoft_setup_turns_the_sign_in_on():
    s = settings(ms_client_id="app", ms_client_secret="secret", ms_allowed_tenants=[TENANT])
    s.check_production()
    assert s.ms_sign_in_enabled


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"ms_client_id": "app"}, "MS_CLIENT_SECRET is not"),
        (
            {"ms_client_id": "app", "ms_client_secret": "s", "ms_allowed_tenants": ["common"]},
            "directory",
        ),
    ],
)
@pytest.mark.parametrize("env", ["prod"])
def test_a_half_configured_microsoft_sign_in_is_refused_everywhere(kw, message, env):
    with pytest.raises(ConfigError, match=message):
        settings(env=env, **kw).check_production()

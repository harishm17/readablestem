"""Settings for the content features, Microsoft sign-in, feedback and usage events."""

from __future__ import annotations

import pytest

from readablestem.config import ConfigError, Settings


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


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
def test_a_half_configured_microsoft_sign_in_is_refused_everywhere(kw, message):
    env = "prod"
    with pytest.raises(ConfigError, match=message):
        settings(env=env, **kw).check_production()

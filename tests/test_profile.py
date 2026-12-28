"""The production profile (ops/production.profile.toml, WS0.9): it covers every setting of
config.py, railway.ts names each of its settings, its hash follows values and image facts and
not the file's order, and a production start that differs from it is named and refused only
once the profile is confirmed."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from readablestem.config import ConfigError, Settings
from readablestem.observability.logging import FIELDS_ATTR
from readablestem.ops import profile

ROOT = Path(__file__).resolve().parents[1]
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


def test_every_setting_is_in_the_profile_or_named_as_operations_and_railway_names_each():
    # The eval gate guards every behaviour setting the profile lists; one in neither list would
    # change what a model is asked without a report noticing.
    shipped = profile.load()
    assert set(shipped.settings) | shipped.operations == set(Settings.model_fields)
    assert not set(shipped.settings) & shipped.operations
    # `railway config apply` deletes a variable that railway.ts does not name.
    railway = (ROOT / ".railway/railway.ts").read_text()
    guide = set(re.findall(r"[A-Z0-9_]+", (ROOT / "docs/deploy-railway.md").read_text()))
    told_to_set = {name for name in shipped.operations if name.upper() in guide}
    assert {name.upper() for name in {*shipped.settings, *told_to_set}} <= set(
        re.findall(r'"([A-Z][A-Z0-9_]+)"', railway)
    )


@pytest.mark.parametrize("confirmed", [False, True])
def test_a_production_start_that_differs_from_the_profile(confirmed, tmp_path, caplog):
    text = profile.PROFILE_PATH.read_text(encoding="utf-8")
    copy = tmp_path / "production.profile.toml"
    copy.write_text(
        text.replace("confirmed = false", f"confirmed = {str(confirmed).lower()}"),
        encoding="utf-8",
    )
    wanted = profile.load(copy)
    production = Settings(_env_file=None, **PROD).production_profile()  # type: ignore[call-arg]
    production.check_production(wanted)  # the profile's own settings start either way

    differing = production.model_copy(update={"feature_image_pages": False})
    caplog.set_level(logging.WARNING, logger="readablestem.ops.profile")
    if confirmed:
        with pytest.raises(
            ConfigError, match="differ from the production profile: FEATURE_IMAGE_PAGES"
        ):
            differing.check_production(wanted)
    else:
        differing.check_production(wanted)  # a wrong guess in the file must not stop production
    (line,) = [r for r in caplog.records if r.getMessage() == "profile_mismatch"]
    # The setting's name, never its value.
    assert getattr(line, FIELDS_ATTR) == {
        "setting": "FEATURE_IMAGE_PAGES",
        "profile": "production",
        "confirmed": confirmed,
    }

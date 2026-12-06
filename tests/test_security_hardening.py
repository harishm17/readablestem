"""Production settings that guard the cron route, the privacy notice and the session cookie,
and the proxy-hops warning (docs/security.md)."""

from __future__ import annotations

import json
from base64 import b64encode

import pytest
from itsdangerous import TimestampSigner
from starlette.requests import Request

from fixtures.web.support import WebEnv, make_settings
from readablestem.config import ConfigError
from readablestem.ops import launch

PROD = {
    "env": "prod",
    "dev_login_enabled": False,
    "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/never",
    "base_url": "https://beta.example.org",
    "session_secret": "s" * 40,
    "google_client_id": "client-id",
    "google_client_secret": "client-secret",
    "openai_api_key": "sk-test",
}
OLD = "o" * 40
NEW = "n" * 40


def prod(tmp_path, **kw):
    return make_settings(tmp_path, **{**PROD, **kw})


def notice_dir(tmp_path, monkeypatch, text: str):
    folder = tmp_path / "templates"
    folder.mkdir(exist_ok=True)
    (folder / "privacy.html").write_text(text)
    monkeypatch.setattr(launch, "TEMPLATES_DIR", folder)


# ------------------------------------------------------------------ cron token


def test_production_refuses_a_short_cron_token(tmp_path):
    with pytest.raises(ConfigError, match="CRON_TOKEN must be at least 32"):
        prod(tmp_path, cron_token="c" * 31).check_production()
    prod(tmp_path, cron_token="c" * 32).check_production()


# ------------------------------------------------------------------ maths on image pages


@pytest.mark.parametrize("flag", ["feature_image_pages"])
def test_production_refuses_image_pages_without_the_maths_rule(tmp_path, flag):
    off = {flag: True, "image_pages_maths_always_required": False}
    with pytest.raises(ConfigError, match="IMAGE_PAGES_MATHS_ALWAYS_REQUIRED must be true"):
        prod(tmp_path, **off).check_production()
    prod(tmp_path, **{flag: True}).check_production()  # the rule on (the default): fine
    prod(tmp_path, image_pages_maths_always_required=False).check_production()  # feature off
    make_settings(tmp_path, **off).check_production()  # outside production, the A/B replay


# ------------------------------------------------------------------ analytics and the notice


def test_production_refuses_analytics_while_the_notice_says_there_is_none(tmp_path):
    with pytest.raises(ConfigError, match="ANALYTICS_ENABLED=true is refused"):
        prod(tmp_path, analytics_enabled=True).check_production()
    prod(tmp_path).check_production()  # off: fine


# ------------------------------------------------------------------ proxy hops


def request_with(headers: dict[str, str]) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": ("10.0.0.9", 1)})


# ------------------------------------------------------------------ session secret rotation


def cookie_from(secret: str, data: dict) -> str:
    payload = b64encode(json.dumps(data).encode())
    return TimestampSigner(secret).sign(payload).decode()


def session_signer(app):
    node = app.build_middleware_stack()
    while node is not None:
        if hasattr(node, "signer"):
            return node.signer
        node = getattr(node, "app", None)
    raise AssertionError("no session middleware")


def test_a_cookie_signed_with_a_previous_secret_is_still_read(tmp_path):
    env = WebEnv(tmp_path, session_secret=NEW, session_secret_previous=f" {OLD} , ")
    assert env.settings.previous_session_secrets == [OLD]
    signer = session_signer(env.app)
    assert signer.unsign(cookie_from(OLD, {"a": 1}).encode(), max_age=60)
    assert signer.unsign(cookie_from(NEW, {"a": 1}).encode(), max_age=60)

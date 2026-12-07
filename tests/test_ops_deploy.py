"""deploy/deploy.sh against a fake gcloud: required settings, idempotence, no secret echo."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "deploy.sh"
FAKE = ROOT / "tests" / "fixtures" / "ops" / "fake_gcloud.py"
CRON_TOKEN = "fake-cron-token-0123456789abcdef"

OPENAI_KEY = "sk-test-0penai-should-never-print"
GOOGLE_SECRET = "GOCSPX-should-never-print"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("openssl") is None,
    reason="needs bash and openssl",
)


@pytest.fixture
def env(tmp_path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "gcloud"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    wrapper.chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    return {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "FAKE_GCLOUD_DIR": str(state),
        "PROJECT_ID": "readablestem-test",
        "REGION": "us-central1",
        "BASE_URL": "https://a11y.example.org",
        "DAILY_SPEND_CAP_USD": "5",
        "PER_USER_DAILY_PAGE_QUOTA": "60",
        "GOOGLE_CLIENT_ID": "1234.apps.googleusercontent.com",
        "CONTACT_EMAIL": "contact@example.org",
        "ADMIN_EMAILS": "a@example.org,b@example.org",
        "ALERT_EMAIL": "alerts@example.org",
        "BILLING_ACCOUNT_ID": "000000-000000-000000",
        "IMAGE_TAG": "test",
        "OPENAI_API_KEY": OPENAI_KEY,
        "GOOGLE_CLIENT_SECRET": GOOGLE_SECRET,
        "SOURCE_URL": "https://github.com/o'brien/readablestem",  # quote must survive YAML
    }


def run(env: dict[str, str], *steps: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *steps],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
        check=False,
    )


def calls(env: dict[str, str]) -> list[dict]:
    path = Path(env["FAKE_GCLOUD_DIR"]) / "calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def commands(env: dict[str, str]) -> list[str]:
    return [" ".join(c["argv"]) for c in calls(env)]


def test_http_base_url_is_refused(env):
    env["BASE_URL"] = "http://a11y.example.org"
    result = run(env)
    assert result.returncode != 0 and "https://" in result.stderr


MS_TENANT = "11111111-1111-4111-8111-111111111111"


def policies(env: dict[str, str]) -> dict[str, dict]:
    return {c["policy"]["displayName"]: c["policy"] for c in calls(env) if "policy" in c}


def test_a_claude_page_cap_that_cannot_hold_a_call_stops_the_deploy_before_anything(env):
    env.update(MODEL_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant-x", MAX_USD_PER_PAGE="0.05")
    result = run(env, "apis")
    assert result.returncode != 0 and "spend limits do not fit" in result.stderr
    assert "MAX_USD_PER_PAGE $0.05" in result.stderr
    assert not (Path(env["FAKE_GCLOUD_DIR"]) / "calls.jsonl").exists()  # nothing was called
    env["MAX_USD_PER_PAGE"] = "1.0"
    assert run(env, "apis").returncode == 0

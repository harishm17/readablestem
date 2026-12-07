"""Product analytics (web/analytics.py): the /m/ proxy to PostHog, the loader, the funnel
markers, and the promises around them.

The upstream is mocked (`analytics.new_client`); nothing here reaches PostHog. The loader's
own behaviour in a browser (skips on other hosts, opt-out, init options, no CSP violation)
is in tests/test_analytics_browser.py.
"""

from __future__ import annotations

import json
import re
import zipfile
from io import BytesIO

import httpx
import pytest

from fixtures.web.support import ALICE, WebEnv, fetch, job_id_from, login, make_pdf, upload
from readablestem.web import analytics

API = analytics.API_HOST


@pytest.fixture
def upstream(monkeypatch):
    """Replace the proxy's HTTP client; `seen` collects the requests it would have sent."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "boom.invalid":
            raise httpx.ConnectError("down")
        if request.url.path.endswith("/array.js"):
            return httpx.Response(
                200, content=b"/* array */", headers={"content-type": "text/plain"}
            )
        if "/config" in request.url.path:
            return httpx.Response(200, json={"supportedCompression": ["gzip"]})
        return httpx.Response(
            200,
            content=b'{"status": 1}',
            headers={"content-type": "application/json", "set-cookie": "ph=1; Path=/"},
        )

    monkeypatch.setattr(
        analytics,
        "new_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return seen


@pytest.fixture
def on(tmp_path):
    env = WebEnv(tmp_path, analytics_enabled=True)
    with env.running() as client:
        env.allow(ALICE)
        env.browser = client
        yield env


@pytest.fixture
def off(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        env.browser = client
        yield env


# --------------------------------------------------------------------------- the flag


def test_analytics_is_off_by_default():
    from readablestem.config import Settings

    assert Settings(_env_file=None).analytics_enabled is False  # type: ignore[call-arg]


# --------------------------------------------------------------------------- the proxy


def test_events_go_to_the_api_host_without_cookies_or_the_callers_address(on, upstream):
    body = b'{"api_key": "x", "event": "e"}'
    response = on.browser.post(
        "/m/i/v0/e/?ip=0&_=1",
        content=body,
        headers={
            "Content-Type": "application/json",
            "Cookie": "readablestem_session=secret",
            "Authorization": "Bearer phc_abc",
            "X-Forwarded-For": "198.51.100.7",
            "X-Real-IP": "198.51.100.7",
            "Forwarded": "for=198.51.100.7",
            "Referer": "https://readablestem.com/jobs/abc",
        },
    )
    assert response.status_code == 200
    request = upstream[0]
    assert str(request.url) == f"{API}/i/v0/e/?ip=0&_=1"
    assert request.method == "POST" and request.content == body
    assert request.headers["content-type"] == "application/json"
    assert request.headers["authorization"] == "Bearer phc_abc"
    for dropped in ("cookie", "referer", "x-forwarded-for", "x-real-ip", "forwarded"):
        assert dropped not in request.headers
    assert "set-cookie" not in response.headers  # PostHog's cookie is not passed to the browser
    assert response.headers["cache-control"] == "no-store"


def test_the_proxy_reaches_only_posthog_hosts(on, upstream):
    for path in ("/m/static/../x", "/m/static/%2e%2e/x", "/m/a%5C..%5Cb", "/m//evil.example/x"):
        on.browser.get(path)
    for request in upstream:
        assert request.url.host in {"us.i.posthog.com", "us-assets.i.posthog.com"}
        assert ".." not in request.url.path


# --------------------------------------------------------------------------- funnel events


def markers(html: str) -> list[tuple[str, dict]]:
    found = re.findall(
        r'<span hidden data-ph-event="([a-z_]+)"[^>]*data-ph-props=\'([^\']*)\'', html
    )
    return [(name, json.loads(props)) for name, props in found]


def sign_in(env: WebEnv, email: str = ALICE):
    client = env.browser
    return login(client, email), client


def test_an_upload_carries_counts_and_no_file_name(on):
    _, client = sign_in(on)
    client.get("/app")  # the sign-in marker
    response = upload(client, make_pdf(2), filename="Midterm-grades-SECRET.pdf")
    job = job_id_from(response)
    page = client.get(f"/jobs/{job}")
    found = markers(page.text)
    assert found == [("document_uploaded", {"page_count": 2, "source": "pdf"})]


# --------------------------------------------------------------------------- generated files


def test_the_loader_is_absent_from_everything_the_tool_produces(on, upstream):
    """The converted document says "No cookies or scripts are used"; that stays true."""
    _, client = sign_in(on)
    job = job_id_from(upload(client, make_pdf(2)))
    on.run_worker()
    outputs: dict[str, str] = {}
    outputs["view"] = client.get(f"/jobs/{job}/view").text
    outputs["download"] = fetch(client, f"/jobs/{job}/download").text
    outputs["demo"] = client.get("/demo").text
    canvas = fetch(client, f"/jobs/{job}/download/canvas")
    cartridge = fetch(client, f"/jobs/{job}/download/cartridge")
    for name, response in (("canvas", canvas), ("cartridge", cartridge)):
        assert response.status_code == 200, name
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            for member in archive.namelist():
                if member.endswith((".html", ".htm", ".xml", ".js")):
                    outputs[f"{name}:{member}"] = archive.read(member).decode("utf-8", "replace")
    assert len(outputs) > 4
    for name, text in outputs.items():
        # JSON-LD is data for search engines, not a script that runs.
        lowered = re.sub(
            r'<script type="application/ld\+json">.*?</script>', "", text, flags=re.S
        ).lower()
        assert "<script" not in lowered, name
        for needle in ("posthog", "analytics", "data-ph-", "/m/static", "/m/i/"):
            assert needle not in lowered, (name, needle)
    # the app's pages around them do carry it
    assert "analytics" in client.get(f"/jobs/{job}").text


# --------------------------------------------------------------------------- footer credit


def test_the_relay_is_rate_limited_per_address(tmp_path, upstream):
    env = WebEnv(tmp_path, analytics_enabled=True, rate_limits_enabled=True)
    with env.running() as client:
        rule = env.ctx.limiter.rules["analytics"]
        env.ctx.limiter.rules["analytics"] = type(rule)(3, rule.window_s)
        codes = [client.post("/m/i/v0/e/", content=b"{}").status_code for _ in range(5)]
        assert codes == [200, 200, 200, 429, 429]
        assert len(upstream) == 3  # refused calls never reach PostHog

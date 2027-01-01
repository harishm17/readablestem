"""Static files: hashed names, long cache lifetimes, and the font as a WOFF2."""

from __future__ import annotations

import gzip
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from fixtures.web.support import ALICE, WebEnv, csrf_from, login, make_settings
from readablestem.web import assets
from readablestem.web.app import create_app

STATIC = assets.STATIC_DIR


@pytest.fixture
def client(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app, follow_redirects=False) as browser:
        yield browser


@pytest.mark.parametrize("path", ["/", "/help"])
def test_a_public_page_answers_a_repeat_visit_with_a_304(client, path):
    first = client.get(path)
    assert first.status_code == 200 and first.headers["cache-control"] == "public, no-cache"
    assert "csrf_token" not in first.text
    again = client.get(path, headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and again.content == b""
    assert client.get(path, headers={"If-None-Match": '"another"'}).status_code == 200


def test_pages_fetched_before_the_click_are_public_and_nobodys_own(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as visitor:
        named = visitor.get("/").headers["speculation-rules"].strip('"')
        rules = visitor.get(named)
        assert rules.headers["content-type"] == "application/speculationrules+json"
        links = rules.json()["prefetch"][0]["where"]["href_matches"]
        assert not {"/privacy", "/terms"} & set(links)  # never shown old
        ahead = {"headers": {"Sec-Purpose": "prefetch"}}
        for link in links:
            page = visitor.get(link, **ahead)
            # Public, and the fetch starts no session (the sign-in page would).
            assert page.headers["cache-control"] == "public, no-cache", link
            assert page.status_code == 200 and "set-cookie" not in page.headers, link
        env.allow(ALICE)
        login(visitor, ALICE)
        assert "speculation-rules" not in visitor.get("/help").headers
        refused = visitor.get("/help", **ahead)
        assert refused.status_code == 403 and ALICE not in refused.text


def test_ten_visitors_share_one_copy_of_the_demo_and_a_signed_in_person_gets_their_own(
    tmp_path, monkeypatch
):
    packed = []

    def compress(data, *args, _compress=gzip.compress, **kwargs):
        packed.append(data)
        return _compress(data, *args, **kwargs)

    monkeypatch.setattr(gzip, "compress", compress)
    env = WebEnv(tmp_path)
    asked = {"headers": {"Accept-Encoding": "gzip"}}
    with env.running() as alice, ThreadPoolExecutor(10) as visitors:
        env.allow(ALICE)
        login(alice, ALICE)
        assert ALICE in alice.get("/demo/compare", **asked).text
        for path in ("/demo/compare", "/demo"):
            packed.clear()
            sent = list(visitors.map(lambda _, at=path: env.client().get(at, **asked), range(10)))
            assert len({page.content for page in sent}) == 1 and ALICE not in sent[0].text
            assert packed == [sent[0].content]
        own = alice.get("/demo/compare", **asked)
        assert ALICE in own.text and own.headers["cache-control"] == "no-store"


def test_text_is_compressed_and_no_two_pages_print_the_same_csrf_token(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        page = client.get("/limits", headers={"Accept-Encoding": "gzip"})
        assert (
            page.headers["content-encoding"] == "gzip" and "Accept-Encoding" in page.headers["vary"]
        )
        assert int(page.headers["content-length"]) < len(page.content) / 2  # a text page packs well
        assert (
            "content-encoding"
            not in client.get("/limits", headers={"Accept-Encoding": "identity"}).headers
        )
        # A conditional request still works against the compressed copy's weak tag.
        again = client.get(
            "/limits", headers={"Accept-Encoding": "gzip", "If-None-Match": page.headers["etag"]}
        )
        assert again.status_code == 304
        # Files that are already compressed are sent as they are.
        font = next((STATIC / "vendor" / "fonts").glob("*.woff2")).name
        sent = client.get(f"/static/vendor/fonts/{font}", headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in sent.headers
        # A signed-in page holds the token (the sign-out form). It is masked for each answer, so
        # the size of a compressed page gives nothing away (BREACH), and each one still works.
        env.allow(ALICE)
        login(client, ALICE)
        first, second = (csrf_from(client.get("/app").text) for _ in range(2))
        assert first != second
        for token in (first, second):
            named = client.post("/account/name", data={"csrf_token": token, "name": "A"})
            assert named.status_code < 400


def test_nothing_else_loses_its_no_store_and_traversal_is_still_refused(client):
    assert client.get("/jobs/abc").headers["cache-control"] == "no-store"
    assert client.get("/static/../config.py").status_code in {400, 404}
    assert client.get("/static/%2e%2e/config.py").status_code in {400, 404}
    # A name with a null byte, shaped like a hashed one, never reaches the file system.
    assert client.get("/static/a%00b.0123456789ab.css").status_code in {400, 404}
    assert client.get("/static/%2e%2e/%2e%2e/etc/passwd.0123456789ab.txt").status_code in {400, 404}


def test_the_manifest_and_the_root_icon_answer_and_name_icons_that_exist(client):
    manifest = client.get("/site.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    body = manifest.json()
    assert body["start_url"] == "/"
    for icon in body["icons"]:
        got = client.get(icon["src"])
        assert got.status_code == 200 and got.headers["content-type"] == icon["type"], icon
    touch = client.get("/apple-touch-icon.png")
    assert touch.status_code == 200 and touch.headers["content-type"] == "image/png"

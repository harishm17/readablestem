"""What search engines and crawlers see (web.seo, routes/discovery.py): HEAD, canonical
addresses, robots.txt, sitemap.xml, llms.txt, noindex on private pages,
structured data on public ones, and the addresses of the old showcase."""

from __future__ import annotations

import json
import re

import pytest

from fixtures.web.support import WebEnv
from readablestem.web import seo


@pytest.fixture
def env(tmp_path):
    return WebEnv(tmp_path)


def json_ld(html: str) -> list[dict]:
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    return [json.loads(block) for block in blocks]


def description(html: str) -> str:
    match = re.search(r'<meta name="description" content="([^"]*)"', html)
    assert match
    return match.group(1)


def test_www_and_trailing_slashes_redirect_to_one_address(env):
    base = env.settings.base_url.rstrip("/")
    host = base.split("://", 1)[1]
    with env.running() as client:
        www = client.get("/limits?x=1", headers={"host": f"www.{host}"})
        assert www.status_code == 301 and www.headers["location"] == f"{base}/limits?x=1"
        slash = client.get("/privacy/")
        assert slash.status_code == 301 and slash.headers["location"] == "/privacy"
        assert client.get("/").status_code == 200
        assert client.post("/privacy/").status_code != 301  # only GET and HEAD move


@pytest.mark.parametrize(
    "path",
    ["//evil.example/", "/%5Cevil.example/", "/%09/evil.example/", "/x%0d%0aSet-Cookie:%20a=1/"],
)
def test_a_trailing_slash_never_redirects_to_another_address(env, path):
    base = env.settings.base_url.rstrip("/")
    host = base.split("://", 1)[1]
    with env.running() as client:
        for headers in ({}, {"host": f"www.{host}"}):
            answer = client.get(f"http://testserver{path}", headers=headers)
            assert answer.status_code == 404 and "location" not in answer.headers, (path, headers)


def test_public_pages_carry_structured_data_and_private_ones_noindex(env):
    with env.running() as client:
        public = {page.path: client.get(page.path).text for page in seo.PUBLIC_PAGES}
        private = {path: client.get(path).text for path in ("/login", "/missing")}
    for path, html in public.items():
        assert 'name="robots"' not in html, path
        assert f'rel="canonical" href="{env.settings.base_url.rstrip("/")}{path}"' in html, path
        (data,) = json_ld(html)
        types = {node["@type"] for node in data["@graph"]}
        assert {"WebSite", "SoftwareApplication", "Person", "WebPage"} <= types, path
        app = next(n for n in data["@graph"] if n["@type"] == "SoftwareApplication")
        assert app["offers"]["price"] == "0" and app["isAccessibleForFree"] is True
        assert app["applicationCategory"] == "EducationalApplication"
        person = next(n for n in data["@graph"] if n["@type"] == "Person")
        assert person["name"] == "Harish Manoharan" and person["url"] == seo.AUTHOR_URL
    for path, html in private.items():
        assert '<meta name="robots" content="noindex">' in html, path
        assert not json_ld(html), path
    app_pages = [html for path, html in public.items() if path != "/demo"]
    descriptions = [description(html) for html in app_pages]
    assert len(set(descriptions)) == len(descriptions)
    assert all(len(d) <= 170 for d in descriptions), descriptions


def test_structured_data_cannot_be_closed_by_page_text():
    tag = str(seo.json_ld_tag({"name": "</script><script>alert(1)</script> & more"}))
    assert tag.count("</script>") == 1 and "<script>alert" not in tag
    body = tag.removeprefix('<script type="application/ld+json">').removesuffix("</script>")
    assert json.loads(body)["name"].startswith("</script>")


# What the production sitemap listed under /showcase/ when the static site was removed.
OLD_EXAMPLES = ("fixture-lecture-notes", "physics-2-1", "physics-2-2", "physics-2-3")
OLD_ADDRESSES = [
    "/showcase/",
    *(f"/showcase/{page}/" for page in ("attribution", "before-after", "method", "stemcheck")),
    "/showcase/examples/",
    *(f"/showcase/examples/{example}/" for example in OLD_EXAMPLES),
    *(f"/showcase/examples/{example}/listen.html" for example in OLD_EXAMPLES),
]


def test_every_old_showcase_address_leads_to_a_page_in_one_step(env):
    with env.running() as client:
        for path in [*OLD_ADDRESSES, "/showcase", "/showcase/method/index.html", "/showcase/x/y"]:
            moved = client.get(path)
            assert moved.status_code == 301, path
            page, _, part = moved.headers["location"].partition("#")
            answer = client.get(page)
            assert page.startswith("/") and answer.status_code == 200, path
            assert not part or f'id="{part}"' in answer.text, path


def test_sitemap_and_llms_list_the_same_pages_each_with_its_own_date(env):
    site = env.settings.base_url.rstrip("/")
    with env.running() as client:
        sitemap = client.get("/sitemap.xml").text
        llms = client.get("/llms.txt").text
        statuses = {page.path: client.get(page.path).status_code for page in seo.PUBLIC_PAGES}
    assert set(statuses.values()) == {200}
    assert {"/status", "/pricing", "/security"} <= seo.PUBLIC_PATHS
    listed = {u for u in re.findall(r"\]\((https?://[^)]+)\)", llms) if u.startswith(site)}
    assert listed == {site + page.path for page in seo.PUBLIC_PAGES}
    for page in seo.PUBLIC_PAGES:
        assert f"<loc>{site}{page.path}</loc><lastmod>{page.updated}</lastmod>" in sitemap


def test_robots_and_head_requests_are_answered(env):
    with env.running() as client:
        for path in ("/", "/robots.txt", "/sitemap.xml", "/.well-known/security.txt"):
            got, head = client.get(path), client.head(path)
            assert head.status_code == got.status_code == 200, path
            assert head.content == b"", path

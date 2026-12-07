"""The guides under /guides/ (web/routes/pages.py, templates/guide_*.html): each one a
server-rendered page with a visible date, an Article in its structured data, a place in the
sitemap and llms.txt, a link from the footer, a Sources list, and no claim that
ReadableSTEM makes anything conform."""

from __future__ import annotations

import json
import re

import pytest

from fixtures.web.support import WebEnv
from readablestem.web import seo

ADA = seo.ADA_GUIDE
COMPARE = seo.COMPARE_GUIDE
GUIDES = (ADA, COMPARE)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(seo, "SHOWCASE_DIR", tmp_path / "no-showcase")
    return WebEnv(tmp_path)


def flat(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def graph(html: str) -> list[dict]:
    (block,) = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    return json.loads(block)["@graph"]


def urls(node) -> set[str]:
    """Every "url" value anywhere in the JSON-LD."""
    if isinstance(node, list):
        return set().union(*(urls(n) for n in node))
    if isinstance(node, dict):
        found = {node["url"]} if isinstance(node.get("url"), str) else set()
        return found.union(*(urls(v) for v in node.values()))
    return set()


def client_html(env, path: str) -> str:
    with env.running() as client:
        return client.get(path).text


@pytest.mark.parametrize("path", GUIDES)
def test_no_guide_claims_conformance_or_ranks_the_tools(env, path):
    text = flat(client_html(env, path)).lower()
    assert "it assists; it does not certify" in text
    for phrase in (
        "readablestem is compliant",
        "readablestem is accessible",
        "makes your",
        "guarantee",
        "ensures compliance",
        "ada compliant",
        "wcag compliant",
        "beats",
        "outperform",
        "best ",
    ):
        assert phrase not in text, phrase

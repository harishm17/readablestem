"""The demo beside its PDF (`/demo/compare`, routes/demo_compare.py)."""

from __future__ import annotations

import re

import pytest

from fixtures.web.support import WebEnv
from readablestem.web import page_images
from readablestem.web.routes import demo_compare


@pytest.fixture
def env(tmp_path):
    return WebEnv(tmp_path)


def test_the_page_shows_every_part_chosen_from_the_stored_demo(env):
    """Fails when the demo was converted again and a page or an equation of the committed
    choice (`PAGES`, `EQUATIONS`) is no longer in it: choose others."""
    with env.running() as client:
        page = client.get("/demo/compare").text
        demo = client.get("/demo").text
        style = client.get(re.search(r'href="(/demo/compare/document\.css[^"]*)"', page)[1])
    for number in demo_compare.PAGES:
        assert f'id="page-{number}"' in page, f"page {number} is not in the demo"
    for element_id in demo_compare.EQUATIONS:
        assert f'id="equation-{element_id}"' in page, f"{element_id} is not in the demo"
    # what a page became is what the demo has: the same elements, and no link left hanging
    shown = "".join(re.findall(r'<div class="compare-doc converted">(.*?)</section>', page, re.S))
    ids = re.findall(r'\bid="(p\d+-e\d+)"', shown)
    assert ids and all(f'id="{element_id}"' in demo for element_id in ids)
    assert all(f'id="{target}"' in page for target in re.findall(r'href="#([^"]+)"', page))
    assert style.headers["content-type"].startswith("text/css")


def test_a_picture_is_drawn_once_and_only_when_the_page_shows_it(env, monkeypatch):
    drawn = []

    def child(args, pdf, timeout_s):
        drawn.append(args)
        return page_images.PNG_MAGIC + b"picture"

    monkeypatch.setattr(page_images, "_child", child)
    monkeypatch.setattr(demo_compare, "_DRAWN", {})
    with env.running() as client:
        page = client.get("/demo/compare").text
        urls = sorted(set(re.findall(r'src="(/demo/compare/pictures/[^"]+)"', page)))
        for _ in range(2):
            assert all(client.get(url).status_code == 200 for url in urls)
        assert len(drawn) == len(urls) >= len(demo_compare.PAGES)
        for other in ("page-1000", "p1-e0", "page-4%2F..", "report"):
            assert client.get(f"/demo/compare/pictures/{other}.png").status_code == 404
    assert len(drawn) == len(urls)

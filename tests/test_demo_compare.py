"""The demo beside its PDF (`/demo/compare`, routes/demo_compare.py)."""

from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from fixtures.web.support import WebEnv
from readablestem.web import page_images
from readablestem.web.routes import demo_compare


@pytest.fixture
def env(tmp_path):
    return WebEnv(tmp_path)


def test_the_page_shows_every_part_chosen_from_the_stored_demo(env):
    """Fails when the demo was converted again and a page of the committed choice (`PAGES`)
    is no longer in it (choose another), or a numbered equation has no reading in the table."""
    with env.running() as client:
        page = client.get("/demo/compare").text
        demo = client.get("/demo").text
        style = client.get(re.search(r'href="(/demo/compare/document\.css[^"]*)"', page)[1])
    for number in demo_compare.PAGES:
        assert f'id="page-{number}"' in page, f"page {number} is not in the demo"
    report = (demo_compare.DEMO_DIR / "report.json").read_text(encoding="utf-8")
    labels = re.findall(r'"equation_label": "([^"]+)"', report)
    assert labels and all(f"Equation {label}, page" in page for label in labels)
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


def test_a_finished_picture_does_not_wait_for_one_being_drawn(env, monkeypatch):
    drawing, go_on = threading.Event(), threading.Event()

    def child(args, pdf, timeout_s):
        if args[1] == "7":  # page 8
            drawing.set()
            go_on.wait(30)
        return page_images.PNG_MAGIC + b"picture"

    monkeypatch.setattr(page_images, "_child", child)
    monkeypatch.setattr(demo_compare, "_DRAWN", {})
    with env.running() as client, ThreadPoolExecutor(2) as visitors:
        first, slow = (f"/demo/compare/pictures/page-{n}.png" for n in (3, 8))
        assert client.get(first).status_code == 200
        waiting = visitors.submit(client.get, slow)
        try:
            assert drawing.wait(10)
            assert visitors.submit(client.get, first).result(timeout=10).status_code == 200
            assert not waiting.done()
        finally:
            go_on.set()
        assert waiting.result(timeout=10).status_code == 200

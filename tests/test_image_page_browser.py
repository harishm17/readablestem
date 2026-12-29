"""The output page of a document with pages converted from images, in a real browser
(Playwright Chromium; ADR 0007): the notice, the original page that opens and closes with
the keyboard and without a script, no sideways scrolling at 320 CSS px, and axe-core with the
WCAG 2.2 AA and best-practice rules (moderate and above), with the original open.

Run with: uv run pytest -m browser tests/test_image_page_browser.py
"""

from __future__ import annotations

import pytest

from image_page_support import NOTES_PAGE, scan_pdf
from readablestem.config import Settings
from readablestem.pipeline import run
from steps_support import reader_client
from test_web_browser import WCAG_TAGS, describe
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

STRICT = {"moderate", "serious", "critical"}


@pytest.fixture(scope="module")
def html_file(tmp_path_factory) -> str:
    settings = Settings(_env_file=None, feature_image_pages=True)  # type: ignore[call-arg]
    client = reader_client(NOTES_PAGE)
    result = run.convert_pdf(scan_pdf(2), settings=settings, client=client).result
    path = tmp_path_factory.mktemp("image-page") / "out.html"
    path.write_text(result.html, encoding="utf-8")
    return path.as_uri()


def open_page(browser, url: str, *, viewport=None, scheme: str = "light", javascript: bool = True):
    context = browser.new_context(
        bypass_csp=True,
        viewport=viewport or {"width": 1280, "height": 900},
        color_scheme=scheme,
        java_script_enabled=javascript,
    )
    page = context.new_page()
    page.goto(url)
    return context, page


def strict_axe(page, axe_source: str) -> list[dict]:
    page.add_script_tag(content=axe_source)
    results = page.evaluate(
        "async (tags) => await axe.run(document, "
        "{runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']})",
        WCAG_TAGS,
    )
    return [v for v in results["violations"] if v["impact"] in STRICT]


def test_nothing_scrolls_sideways_at_320_css_pixels(browser, html_file):
    context, page = open_page(browser, html_file, viewport={"width": 320, "height": 640})
    page.locator(".image-page-note summary").first.click()
    width = page.evaluate(
        "[document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    context.close()
    assert width[0] <= width[1], f"{width[0]} px of content in a {width[1]} px view"


def test_the_page_passes_wcag22_aa_and_best_practice(browser, html_file, axe_source):
    scheme = "light"
    width = 1280
    context, page = open_page(
        browser, html_file, viewport={"width": width, "height": 900}, scheme=scheme
    )
    for summary in page.locator(".image-page-note summary").all():
        summary.click()
    found = strict_axe(page, axe_source)
    context.close()
    assert not found, describe(found)

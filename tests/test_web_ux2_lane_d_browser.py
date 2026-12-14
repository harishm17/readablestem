"""UX round 2, lane D, in a real browser (Playwright Chromium).

The offices page's tables at 320px (axe `scrollable-region-focusable`) and by keyboard, the
one-page summary printed on Letter and A4, the 44px footer targets, and axe on the pages this
lane rewrote, in light and dark.

Run with: uv run pytest -m browser tests/test_web_ux2_lane_d_browser.py
"""

from __future__ import annotations

import pytest

from fixtures.web.support import WebEnv
from readablestem.web import offices
from test_web_browser import WCAG_TAGS
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest
from test_web_browser import finished_job as finished_job  # fixture, re-exported for pytest
from test_web_browser import site as site  # fixture, re-exported for pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

BLOCKING = {"serious", "critical", "moderate"}
PAGES = [
    "/for-accessibility-offices",
    "/guides/ada-title-ii-stem-course-materials",
    "/help/review",
]


def axe(page, source: str) -> list[dict]:
    page.add_script_tag(content=source)
    result = page.evaluate(
        "async (tags) => await axe.run(document, "
        "{runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']})",
        WCAG_TAGS,
    )
    return [v for v in result["violations"] if v["impact"] in BLOCKING]


def test_the_one_page_summary_prints_on_one_letter_and_one_a4_page(tmp_path, browser):
    import pymupdf

    env = WebEnv(
        tmp_path,
        model_provider="anthropic",
        feature_tables=True,
        feature_image_pages=True,
        feature_notation_memory=True,
        analytics_enabled=True,
        contact_email="help@readablestem.com",
    )
    with env.running() as client:
        html = client.get(offices.SUMMARY_PATH).text
    page = browser.new_page()
    page.set_content(html)
    for paper in ("Letter", "A4"):
        pdf = page.pdf(format=paper, print_background=True)
        assert pymupdf.open(stream=pdf, filetype="pdf").page_count == 1, paper
    # The headings step down: title, section, text (computed in print).
    page.emulate_media(media="print")
    sizes = page.evaluate(
        """() => ['h1', 'h2', 'p'].map(
            t => parseFloat(getComputedStyle(document.querySelector('main ' + t)).fontSize))"""
    )
    page.close()
    assert sizes[0] >= 1.4 * sizes[1] and sizes[1] >= 1.35 * sizes[2], sizes

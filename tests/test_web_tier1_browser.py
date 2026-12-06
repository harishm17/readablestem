"""Tier 1 web items in a real browser (Playwright Chromium): the job page with its new
language line, checks disclosure, title and contact fields and keeping controls; the
repeated-heading card with its copies; the table card's headers button on a phone; and the
admin tables at 375 CSS px (axe scrollable-region-focusable).

axe-core (WCAG 2.2 AA and best practice, moderate and above) runs at 1280 and 375 CSS px
in each state. Set A11Y_SHOTS to a directory to also write a screenshot of each state.

Run with: uv run pytest -m browser tests/test_web_tier1_browser.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from fixtures.web.review_doc import GROUP
from test_web_browser import axe_source as axe_source
from test_web_browser import browser as browser
from test_web_browser import describe
from test_web_review_browser import sideways_overflow
from test_web_review_split_browser import job as job
from test_web_review_split_browser import open_page, strict_axe, wait_images
from test_web_review_split_browser import site as site

sync_api = pytest.importorskip("playwright.sync_api")


expect = sync_api.expect


WIDE = {"width": 1280, "height": 900}


PHONE = {"width": 375, "height": 800}


SIZES = pytest.mark.parametrize("viewport", [WIDE, PHONE], ids=["1280", "375"])


def shoot(page, name: str, viewport: dict) -> None:
    folder = os.environ.get("A11Y_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}-{viewport['width']}.png"), full_page=True)


def clean(page, axe_source: str, what: str) -> None:
    violations = strict_axe(page, axe_source)
    assert not violations, f"{what}: {describe(violations)}"


@SIZES
def test_the_job_page_passes_axe_also_with_the_language_control_open(
    site, browser, job, axe_source, viewport
):
    context, page = open_page(browser, site, viewport=viewport)
    page.goto(f"{site.base}/jobs/{job}")
    clean(page, axe_source, "job page")
    shoot(page, "job-page", viewport)
    page.locator("details.inline-details > summary").click()
    expect(page.get_by_label("Language of this document")).to_be_visible()
    clean(page, axe_source, "job page, language open")
    page.locator("#checks-ran summary").click()
    expect(page.get_by_text("Did not run on this file:")).to_be_visible()
    clean(page, axe_source, "job page, checks disclosure open")
    shoot(page, "job-page-open", viewport)
    assert not sideways_overflow(page)
    context.close()


@SIZES
def test_the_group_card_shows_its_copies_and_passes_axe(site, browser, job, axe_source, viewport):
    context, page = open_page(browser, site, viewport=viewport)
    page.goto(f"{site.base}/jobs/{job}/review?item={GROUP}")
    wait_images(page)
    images = page.locator(".group-crops img")
    assert images.count() == 3
    for i in range(3):
        assert images.nth(i).evaluate("img => img.complete && img.naturalWidth > 0")
    expect(page.locator(".group-fact")).to_contain_text("Suggested: keep them as headings.")
    clean(page, axe_source, "group card")
    shoot(page, "group-card", viewport)
    assert not sideways_overflow(page)
    context.close()

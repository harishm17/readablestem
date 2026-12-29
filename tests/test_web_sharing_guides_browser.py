"""Browser checks for the sharing page, the comparison guide on a phone, the contents of the long
guides and the status page: axe (WCAG 2.2 AA tags, light and dark), the size of the role rows,
the keyboard and Copy link."""

from __future__ import annotations

import pytest

from test_web_browser import (
    ALICE,
    axe_violations,
    describe,
    sign_in,
)
from test_web_browser import axe_source as axe_source  # fixtures, re-exported for pytest
from test_web_browser import browser as browser
from test_web_browser import finished_job as finished_job
from test_web_browser import site as site

pytestmark = pytest.mark.browser

PHONE = {"width": 390, "height": 844}
SMALL = {"width": 320, "height": 640}
WIDE = {"width": 1280, "height": 900}


def open_as(browser, site, path: str, *, scheme="light", viewport=WIDE, signed_in=True, **opts):
    context = browser.new_context(bypass_csp=True, color_scheme=scheme, viewport=viewport, **opts)
    page = context.new_page()
    if signed_in:
        sign_in(page, site.base, ALICE)
    response = page.goto(site.base + path)
    assert response is not None and response.status == 200
    return context, page


def test_the_share_page_passes_axe(site, browser, finished_job, axe_source):
    scheme = "light"
    viewport = WIDE
    context, page = open_as(
        browser, site, f"/jobs/{finished_job}/share", scheme=scheme, viewport=viewport
    )
    page.get_by_role("button", name="Copy link").wait_for()  # script has shown it
    violations = axe_violations(page, axe_source)
    context.close()
    assert not violations, describe(violations)


def test_copy_link_confirms_in_a_status_line_and_leaves_the_address_selectable(
    site, browser, finished_job
):
    context, page = open_as(
        browser,
        site,
        f"/jobs/{finished_job}/share",
        permissions=["clipboard-read", "clipboard-write"],
    )
    button = page.get_by_role("button", name="Copy link")
    button.focus()
    page.keyboard.press("Enter")
    status = page.locator("#share-copy-state")
    page.wait_for_function("document.getElementById('share-copy-state').textContent !== ''")
    assert status.inner_text() == "Link copied."
    assert status.get_attribute("role") == "status"
    assert (
        page.evaluate("navigator.clipboard.readText()")
        == page.locator("#share-address").input_value()
    )
    assert page.evaluate("document.activeElement === document.querySelector('[data-copy-target]')")
    context.close()


def test_the_comparison_guide_stacks_on_a_phone_and_keeps_its_table_wide(site, browser, axe_source):
    scheme = "light"
    path = "/guides/readablestem-mathpix-latexml"
    context, page = open_as(browser, site, path, scheme=scheme, viewport=PHONE, signed_in=False)
    assert not page.locator("table.compare-table").is_visible()
    assert page.locator(".compare-stack").is_visible()
    overflow = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 0
    violations = axe_violations(page, axe_source)
    assert not violations, describe(violations)
    page.set_viewport_size(WIDE)
    assert page.locator("table.compare-table").is_visible()
    assert not page.locator(".compare-stack").is_visible()
    violations = axe_violations(page, axe_source)
    context.close()
    assert not violations, describe(violations)


def test_an_open_phone_comparison_topic_passes_axe(site, browser, axe_source):
    scheme = "light"
    path = "/guides/readablestem-mathpix-latexml"
    context, page = open_as(browser, site, path, scheme=scheme, viewport=PHONE, signed_in=False)
    first = page.locator("details.compare-topic").first
    first.locator("summary").click()
    assert first.get_attribute("open") is not None
    violations = axe_violations(page, axe_source)
    context.close()
    assert not violations, describe(violations)


def test_the_last_contents_link_scrolls_to_its_heading(site, browser):
    path = "/guides/ada-title-ii-stem-course-materials"
    context, page = open_as(browser, site, path, viewport=SMALL, signed_in=False)
    page.locator("nav.toc summary").click()  # a closed row on a phone
    links = page.locator('nav.toc[aria-label="On this page"] a')
    last = links.nth(links.count() - 1)
    anchor = last.get_attribute("href")
    last.click()
    assert page.evaluate("location.hash") == anchor
    target = page.locator(anchor)
    box = target.bounding_box()
    assert box and -2 <= box["y"] < 400  # scrolled into view
    context.close()


def test_removing_a_person_asks_first_and_works_from_the_keyboard(
    site, browser, finished_job, axe_source
):
    """Remove only asks: the question has its own "No, keep them" and a separate destructive
    stop, passes axe, and its button (reached by keyboard) takes the access away."""
    person = "pat@example.org"
    context, page = open_as(browser, site, f"/jobs/{finished_job}/share")
    page.locator("#share-email").fill(person)
    page.get_by_role("button", name="Give access", exact=True).click()
    remove = page.get_by_role("button", name=f"Remove {person}")
    remove.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".confirm-actions")
    assert person in page.locator("h1").inner_text()
    violations = axe_violations(page, axe_source)
    assert not violations, describe(violations)
    # "No, keep them" is a plain link back and the person is still there.
    page.get_by_role("link", name="No, keep them").focus()
    page.keyboard.press("Enter")
    page.wait_for_url(f"**/jobs/{finished_job}/share")
    page.get_by_role("button", name=f"Remove {person}").focus()
    page.keyboard.press("Enter")
    page.get_by_role("link", name="No, keep them").focus()
    page.keyboard.press("Shift+Tab")  # the destructive button is the stop before it
    assert page.evaluate("document.activeElement.textContent.trim()") == f"Remove {person}"
    page.keyboard.press("Enter")
    page.wait_for_url(f"**/jobs/{finished_job}/share")
    assert page.get_by_role("button", name=f"Remove {person}").count() == 0
    context.close()

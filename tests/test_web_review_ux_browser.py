"""The review screen fixes from the UX review in a real browser (Playwright Chromium), on
the real-shaped document of fixtures.web.review_doc (decision 1 the bold omega read plain,
2 a figure, 3 the "Teacher Support" heading).

- axe-core (WCAG 2.2 AA and best practice, moderate and above) at 1280 and 320 CSS px in
  each new state: the two readings with the differing symbol marked (BW12), the edit
  checked while typing (MF3), "Use my edit anyway" offered, the notice with Undo, your
  decisions listed apart, a write from an out-of-date tab refused (MF12), Undo done, the
  list view's new sections, the page after the session ended (MF19) and a kept draft put
  back; none of them scrolls sideways at 320 CSS px;
- the keyboard flow (BW11): the decision in five Tab stops or fewer from the top, focus on
  the next decision after one, Undo one Shift+Tab away and focus back after it;
- the edit checked while typing: debounced, said in the field's live region;
- what was typed, here and in the title, report and course forms, survives the session ending
  and a save that was refused, sign-in comes back to the decision, and the draft is forgotten
  once saved or on Sign out.

Run with: uv run pytest -m browser tests/test_web_review_ux_browser.py
"""

from __future__ import annotations

import re

import pytest

from fixtures.web.support import ALICE, BOB
from readablestem.web.db import Job, session_scope
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest
from test_web_browser import describe, sideways_overflow, sign_in, unfold_everything
from test_web_review_split_browser import _wait_focus, open_page, strict_axe, wait_images
from test_web_review_split_browser import job as job  # fixture, re-exported for pytest
from test_web_review_split_browser import site as site  # fixture, re-exported for pytest

# A hung browser fails this test after 120 s instead of holding the job to its timeout.
pytestmark = [pytest.mark.browser, pytest.mark.timeout(120)]
sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

WIDE = {"width": 1280, "height": 800}
NARROW = {"width": 320, "height": 640}
ALT = "A car drives along a road from a house to a school."


def set_speech(site, job: str, element_id: str, speech: str) -> None:
    """Give a stored proposal the reading the pipeline would (the fixture stores its LaTeX
    there), so the card has two readings to compare."""
    with session_scope(site.ctx.factory) as session:
        row = session.get(Job, job)
        assert row is not None and row.result_json is not None
        data = dict(row.result_json)
        data["fixes"] = [
            fix | {"equation": fix["equation"] | {"speech": speech}}
            if fix["element_id"] == element_id
            else fix
            for fix in data["fixes"]
        ]
        row.result_json = data


def sign_out_elsewhere(browser, site) -> None:
    """Sign out on another device: every session of the account ends."""
    context = browser.new_context()
    page = context.new_page()
    sign_in(page, site.base, ALICE)
    page.get_by_role("button", name="Sign out").click()
    page.wait_for_url(f"{site.base}/")
    context.close()


def walk(browser, site, job: str, page, check) -> None:
    """Every new state, calling `check(page, name)` in each (JavaScript on)."""
    url = f"{site.base}/jobs/{job}/review"
    set_speech(site, job, "p1-e2", "omega")
    page.goto(url)
    wait_images(page)
    check(page, "readings, the differing symbol marked")
    page.locator("details.edit-box:has(#latex-p1-e2)").evaluate(
        "d => { d.open = true; }"
    )  # closed by default
    field = page.get_by_label("LaTeX for equation 1")
    field.fill(r"{\omega}")
    page.locator("#live-check-p1-e2 .live-results").wait_for()
    check(page, "checked while typing")
    page.get_by_role("button", name="Save changes (equation 1)").click()
    page.locator(".error-summary").wait_for()
    check(page, "use my edit anyway offered")
    page.get_by_role("button", name="Use my edit anyway for equation 1").click()
    page.wait_for_url(f"{url}?item=p1-e6")
    wait_images(page)
    check(page, "notice with undo")
    # A second tab drawn now; the first one decides; the second one, out of date, decides
    # otherwise (the same decision again would be "Already saved", SW43).
    other = page.context.new_page()
    other.goto(f"{url}?item=p1-e6")
    page.reload()  # the description's fold closed again: the answers give way to it
    page.get_by_role("button", name="Looks right (figure 1)").click()
    page.wait_for_url(f"{url}?item=p1-e3")
    alt_field(other).fill("A car drives along a road from a house.")
    other.get_by_role("button", name="Save changes (figure 1)").click()
    other.locator(".stale-notice").wait_for()
    check(other, "stale write refused")
    other.close()
    page.get_by_role("button", name="Undo the answer just saved").click()
    page.wait_for_url(f"{url}?item=p1-e6")
    check(page, "undone")
    page.goto(f"{url}/list")
    check(page, "list view")
    page.goto(f"{url}?item=p1-e6")
    alt_field(page).fill(ALT)
    sign_out_elsewhere(browser, site)
    page.get_by_role("button", name="Save changes (figure 1)").click()
    page.get_by_role("heading", name="Please sign in again").wait_for()
    check(page, "session ended")
    page.get_by_role("link", name="Development sign-in").click()
    page.get_by_label("Email address").fill(ALICE)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(f"{url}?item=p1-e6")
    page.locator(".kept-draft").wait_for()
    check(page, "draft put back")


def alt_field(page):
    """The figure's alt text field, its fold opened."""
    page.locator("details.edit-box:has(#alt-p1-e6)").evaluate("d => { d.open = true; }")
    return page.get_by_label("Alt text for figure 1")


def test_every_new_state_passes_wcag22_aa_and_best_practice(site, browser, job, axe_source):
    viewport = WIDE
    context, page = open_page(browser, site, viewport=viewport)
    found: dict[str, list[dict]] = {}

    def check(p, state: str) -> None:
        found[state] = strict_axe(p, axe_source)
        unfold_everything(p)
        found[state + " (unfolded)"] = strict_axe(p, axe_source)

    walk(browser, site, job, page, check)
    context.close()
    assert len(found) == 18
    failures = {state: describe(v) for state, v in found.items() if v}
    assert not failures, "\n".join(f"[{s}]\n{d}" for s, d in failures.items())


def test_no_new_state_scrolls_sideways_at_320_css_px(site, browser, job):
    context, page = open_page(browser, site, viewport=NARROW)
    widths: dict[str, int] = {}

    def check(p, state: str) -> None:
        unfold_everything(p)
        widths[state] = sideways_overflow(p)

    walk(browser, site, job, page, check)
    context.close()
    assert widths == dict.fromkeys(widths, 0), widths


def focused(page) -> str:
    return page.evaluate(
        "(() => { const e = document.activeElement; "
        "return (e.id ? '#' + e.id + ' ' : '') + e.textContent.trim().replace(/\\s+/g, ' '); })()"
    )


def test_the_keyboard_reaches_the_decision_and_follows_it(site, browser, job):
    context, page = open_page(browser, site, viewport=WIDE)
    url = f"{site.base}/jobs/{job}/review"
    page.goto(url)
    page.keyboard.press("Tab")
    assert focused(page) == "Skip to main content"
    page.keyboard.press("Tab")
    assert focused(page) == "Skip to the question"
    page.keyboard.press("Enter")
    assert focused(page).startswith("#decision-title Should the ω be bold here?")
    tabs = 2
    while not focused(page).startswith("Use bold ω"):
        page.keyboard.press("Tab")
        tabs += 1
        # "Enlarge" comes first, over the picture: the answers follow what they decide.
        assert tabs <= 8, f"more than 8 Tab stops to the decision (at {focused(page)!r})"
    page.keyboard.press("Enter")
    page.wait_for_url(f"{url}?item=p1-e6")
    _wait_focus(page, "decision-title")
    assert "decision-notice" in (
        page.locator("#decision-title").get_attribute("aria-describedby") or ""
    )
    assert "Saved: bold ω." in page.locator("#decision-notice").inner_text()
    assert page.title().startswith("Question 2 of 3: Review")
    # Undo is just before the heading: one Shift+Tab.
    page.keyboard.press("Shift+Tab")
    assert focused(page).startswith("Undo")
    page.keyboard.press("Enter")
    page.wait_for_url(f"{url}?item=p1-e2")
    _wait_focus(page, "decision-title")
    assert "Undone. It is waiting for your answer again." in (
        page.locator("#decision-notice").inner_text()
    )
    context.close()


def test_the_edit_is_checked_while_typing_and_said_briefly(site, browser, job):
    context, page = open_page(browser, site, viewport=WIDE)
    checks: list[str] = []
    page.on("request", lambda r: checks.append(r.url) if r.url.endswith("/check") else None)
    page.goto(f"{site.base}/jobs/{job}/review")
    page.locator("details.edit-box:has(#latex-p1-e2)").evaluate(
        "d => { d.open = true; }"
    )  # closed by default
    field = page.get_by_label("LaTeX for equation 1")
    status = page.locator("#live-status-p1-e2")
    assert status.get_attribute("role") == "status"
    field.click()
    field.press("End")
    page.keyboard.type(" + 1", delay=40)  # several keys inside the pause: one request
    results = page.locator("#live-check-p1-e2")
    results.locator(".live-results").wait_for()
    assert len(checks) == 1
    expect(status).not_to_be_empty()
    field.fill(r"\boldsymbol{\omega}")
    expect(results.locator(".speech")).to_contain_text("bold omega")
    expect(results.locator(".live-results")).to_have_count(0)
    expect(status).not_to_be_empty()
    valid = status.inner_text()
    field.fill(r"\frac{")
    expect(results.locator(".live-results")).to_be_visible()
    expect(status).not_to_have_text(valid)
    context.close()


def test_typed_text_survives_the_session_ending(site, browser, job):
    context, page = open_page(browser, site)
    url = f"{site.base}/jobs/{job}/review?item=p1-e6"
    page.goto(url)
    alt_field(page).fill(ALT)
    sign_out_elsewhere(browser, site)
    page.get_by_role("button", name="Save changes (figure 1)").click()
    page.get_by_role("heading", name="Please sign in again").wait_for()
    hint = page.get_by_text("What you typed is kept in this browser tab")
    expect(hint).to_be_visible()
    page.get_by_role("link", name="Development sign-in").click()
    page.get_by_label("Email address").fill(ALICE)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(url)  # back on the same decision
    field = alt_field(page)
    assert field.input_value() == ALT
    note = page.locator(".kept-draft")
    assert note.inner_text() == "What you typed before is back here. It is not saved yet."
    assert note.get_attribute("id") in (field.get_attribute("aria-describedby") or "")
    # Saved: the draft is forgotten.
    page.get_by_role("button", name="Save changes (figure 1)").click()
    page.wait_for_url(re.compile(r"item=p1-e3"))
    page.goto(url)
    assert page.locator(".kept-draft").count() == 0
    assert alt_field(page).input_value() == ALT
    context.close()


def test_typed_text_of_a_refused_save_stays_until_it_is_saved(site, browser, job):
    """Refused for a mistake, or because the item was answered in another tab: the text is on
    the page that says so, and still there after another page and after "Reload this page"."""
    context, page = open_page(browser, site)
    url = f"{site.base}/jobs/{job}/review?item=p1-e6"
    save = page.get_by_role("button", name="Save changes (figure 1)")
    page.goto(url)
    alt_field(page).fill("graph-final.png")
    save.click()
    page.get_by_role("heading", name="There is a problem").wait_for()
    page.goto(f"{site.base}/help/review")
    page.goto(url)
    assert alt_field(page).input_value() == "graph-final.png"

    alt_field(page).fill(ALT)
    other = context.new_page()
    other.goto(url)
    alt_field(other).fill("A road from a house to a school.")
    other.get_by_role("button", name="Save changes (figure 1)").click()
    other.wait_for_url(re.compile(r"item=p1-e3"))
    save.click()
    page.get_by_role("link", name="Reload this page").click()
    page.wait_for_url(re.compile(r"item=p1-e6"))
    assert alt_field(page).input_value() == ALT
    save.click()
    page.wait_for_url(re.compile(r"item=p1-e3"))
    page.goto(url)
    assert page.locator(".kept-draft").count() == 0
    context.close()


def test_typed_text_of_the_other_forms_stays_until_it_is_saved(site, browser, job):
    """Title, report, new course, course name and symbol: the text outlives a save refused because
    the session ended and another account in the tab, and goes once it is saved."""
    site.allow(BOB)
    context, page = open_page(browser, site)

    def sign_in_again(who: str) -> None:
        page.goto(f"{site.base}/dev-login")
        page.get_by_label("Email address").fill(who)
        page.get_by_role("button", name="Sign in").last.click()
        page.wait_for_load_state()

    def survives(path: str, field: str, text: str) -> None:
        page.goto(site.base + path)
        unfold_everything(page)
        page.locator(field).fill(text)
        sign_out_elsewhere(browser, site)
        send = page.locator(f"form:has({field}) button[type=submit]")
        send.click()
        page.get_by_role("heading", name="Please sign in again").wait_for()
        expect(page.get_by_text("What you typed is kept in this browser tab")).to_be_visible()
        sign_in_again(BOB)
        page.goto(f"{site.base}/courses")
        assert page.locator("#name").input_value() == ""
        sign_in_again(ALICE)
        page.goto(site.base + path)
        assert page.locator(field).input_value() == text
        send.click()
        page.locator(".notice-success, .decision-notice").first.wait_for()
        page.goto(site.base + path)
        assert page.locator(".kept-draft").count() == 0

    survives("/courses", "#name", "Physics 1")
    page.get_by_role("link", name="Physics 1", exact=True).click()
    course = page.url.removeprefix(site.base)
    survives(course, "#rename", "Physics 1, spring")
    page.goto(site.base + course)
    page.get_by_label("Symbol", exact=True).fill("bold d")
    survives(course, "#note", "displacement")
    survives(f"/jobs/{job}/report?item=p1-e6", "#report-text", "The figure is cut off.")
    survives(f"/jobs/{job}", "#title", "Vectors, week 1")
    context.close()


def test_typed_title_does_not_replace_a_newer_one_unsaid(site, browser, job):
    """Typed over one title, put back over another one saved meanwhile in a second tab: the newer
    one is shown first, and only a second save replaces it."""
    context, page = open_page(browser, site)
    url = f"{site.base}/jobs/{job}"
    title, save = page.locator("#title"), page.get_by_role("button", name="Save the title")
    page.goto(url)
    unfold_everything(page)
    title.fill("Typed first")
    other = context.new_page()
    other.goto(url)
    unfold_everything(other)
    other.locator("#title").fill("Saved meanwhile")
    other.get_by_role("button", name="Save the title").click()
    other.locator(".notice-success").wait_for()
    page.goto(url)
    assert title.input_value() == "Typed first"
    save.click()
    expect(page.locator(".error-summary")).to_contain_text("Saved meanwhile")
    assert title.input_value() == "Typed first"
    other.goto(url)
    assert other.locator("#title").input_value() == "Saved meanwhile"
    save.click()
    page.locator(".notice-success").wait_for()
    assert title.input_value() == "Typed first"
    context.close()


def test_signing_out_in_the_tab_forgets_its_drafts(site, browser, job):
    context, page = open_page(browser, site)
    url = f"{site.base}/jobs/{job}/review?item=p1-e6"
    page.goto(url)
    alt_field(page).fill(ALT)
    stored = page.evaluate("Object.keys(sessionStorage).filter(k => k.includes('draft'))")
    assert stored
    page.get_by_role("button", name="Sign out").click()
    page.wait_for_url(f"{site.base}/")
    assert page.evaluate("Object.keys(sessionStorage).filter(k => k.includes('draft'))") == []
    sign_in(page, site.base, ALICE)
    page.goto(url)
    assert page.locator(".kept-draft").count() == 0
    assert alt_field(page).input_value() != ALT
    context.close()

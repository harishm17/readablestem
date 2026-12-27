"""The review screen in a real browser (Playwright Chromium), on the real-shaped document
of fixtures.web.review_doc: a bold omega read plain (decision 1), a figure (2), a heading
group (3), an optional note.

- axe-core with the WCAG 2.2 AA and best-practice rules (target size included), failing
  on moderate and above, at 1440 and 390 CSS px, in every state: each decision, an
  optional check opened, accepted items shown, a refused edit, everything decided;
- no sideways scrolling of the page at 320 CSS px in any state; the page image scrolls
  inside its own named region instead;
- every mark on the page image is a link at least 24 x 24 CSS px;
- the whole review can be completed without JavaScript, and after each decision focus is
  on the next decision's heading (with and without JavaScript);
- keyboard shortcuts are on until turned off, list their keys in view, never act while typing,
  and say so when a key has nothing to act on;
- in forced-colors mode the marks keep colours that show on the (white) page image.

Run with: uv run pytest -m browser tests/test_web_review_split_browser.py
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from typing import NamedTuple

import pytest

from fixtures.web.live import live_site, uploaded_job
from fixtures.web.review_doc import GROUP, review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv
from fixtures.web.table_doc import table_pdf
from test_web_browser import WCAG_TAGS, describe, sign_in
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest
from test_web_review_browser import sideways_overflow, unfold_everything
from test_web_review_tables_browser import site as tables_site  # noqa: F401  (a fixture)
from test_web_review_tables_browser import walk as table_walk

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

DESKTOP = {"width": 1440, "height": 900}
PHONE = {"width": 390, "height": 844}
NARROW = {"width": 320, "height": 640}
STRICT = {"moderate", "serious", "critical"}
LONG_NAME = "Physics_Unit_2_Vectors_and_Scalars_Teacher_Edition_With_Worked_Examples_FINAL.pdf"


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Iterator[WebEnv]:
    """The app on a free port, converting every upload into the review document. Nothing
    is stubbed: real validators, assembler and page renderer."""
    env = WebEnv(tmp_path_factory.mktemp("split-browser"), per_user_daily_page_quota=1000)
    with live_site(env, output=review_output()):
        yield env


@pytest.fixture
def job(site, browser) -> str:
    """A fresh finished job (the tests change its review state)."""
    return uploaded_job(site, browser, review_pdf(), name=LONG_NAME)


def open_page(browser, site, *, viewport=DESKTOP, javascript: bool = True, **options):
    # bypass_csp only so axe can be injected; test_web_browser.py checks the CSP itself.
    context = browser.new_context(
        bypass_csp=True, viewport=viewport, java_script_enabled=javascript, **options
    )
    page = context.new_page()
    sign_in(page, site.base, ALICE)
    return context, page


def strict_axe(page, axe_source: str) -> list[dict]:
    page.emulate_media(reduced_motion="reduce")  # ends a colour fade, which axe would measure
    page.add_script_tag(content=axe_source)
    results = page.evaluate(
        "async (tags) => await axe.run(document, "
        "{runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']})",
        WCAG_TAGS,
    )
    return [v for v in results["violations"] if v["impact"] in STRICT]


def wait_images(page) -> None:
    page.wait_for_load_state("networkidle")


def walk(page, site, job: str, check) -> None:
    """Every state of the review screen, calling `check(name)` in each."""
    url = f"{site.base}/jobs/{job}/review"
    page.goto(url)
    wait_images(page)
    check("decision 1: equation")
    page.goto(f"{url}?item=p1-e5")
    check("optional check opened")
    page.goto(f"{url}?accepted=1")
    check("accepted shown")
    page.goto(url)
    page.locator("details.edit-box:has(#latex-p1-e2)").evaluate(
        "d => { d.open = true; }"
    )  # closed by default
    page.get_by_label("LaTeX for equation 1").fill(r"\notacommand{x}")
    page.get_by_role("button", name="Save changes (equation 1)").click()
    page.locator(".error-summary").wait_for()
    check("refused edit")
    page.goto(url)
    page.get_by_role("button", name="Keep plain ω (equation 1)").click()
    page.wait_for_url(f"{url}?item=p1-e6")
    wait_images(page)
    check("decision 2: figure")
    page.reload()  # the description's fold closed again: the answers give way to it
    page.get_by_role("button", name="Looks right (figure 1)").click()
    page.wait_for_url(f"{url}?item={GROUP}")
    wait_images(page)
    check("decision 3: heading group")
    page.get_by_role("button", name=re.compile("^Make bold text")).click()
    page.wait_for_url(url)
    check("all decided")


# The review screen and the table card: the same two checks over the states of each. A walk
# calls `check(name)` in every state of its page.
TABLES = {"width": 1280, "height": 900}


class Walk(NamedTuple):
    site: str  # the name of the fixture that serves the document
    states: Callable  # `walk(page, site, job, check)`
    pdf: Callable[[], bytes]
    name: str
    viewport: dict
    count: int  # the states it visits, each checked folded and unfolded


WALKS = [
    pytest.param(Walk("site", walk, review_pdf, LONG_NAME, DESKTOP, 14), id="review"),
    pytest.param(Walk("tables_site", table_walk, table_pdf, "motion.pdf", TABLES, 18), id="tables"),
]


@pytest.mark.parametrize("case", WALKS)
def test_every_state_passes_wcag22_aa_and_best_practice(request, browser, axe_source, case):
    site = request.getfixturevalue(case.site)
    job = uploaded_job(site, browser, case.pdf(), name=case.name)
    context, page = open_page(browser, site, viewport=case.viewport)
    found: dict[str, list[dict]] = {}

    def check(state: str) -> None:
        found[state] = strict_axe(page, axe_source)
        unfold_everything(page)
        found[state + " (unfolded)"] = strict_axe(page, axe_source)

    case.states(page, site, job, check)
    context.close()
    assert len(found) == case.count
    failures = {state: describe(v) for state, v in found.items() if v}
    assert not failures, "\n".join(f"[{s}]\n{d}" for s, d in failures.items())


@pytest.mark.parametrize("case", WALKS)
def test_no_state_scrolls_sideways_at_320_css_px(request, browser, case):
    site = request.getfixturevalue(case.site)
    job = uploaded_job(site, browser, case.pdf(), name=case.name)
    context, page = open_page(browser, site, viewport=NARROW)
    widths: dict[str, int] = {}

    def check(state: str) -> None:
        unfold_everything(page)
        widths[state] = sideways_overflow(page)

    case.states(page, site, job, check)
    context.close()
    assert widths == dict.fromkeys(widths, 0), widths


REGION_GEOMETRY = """() => {
  const region = document.querySelector('.page-scroll');
  const r = region.getBoundingClientRect();
  const m = document.querySelector('.box.is-current').getBoundingClientRect();
  return {top: m.top - r.top - region.clientTop, left: m.left - r.left - region.clientLeft,
          width: m.width, height: m.height, visibleWidth: region.clientWidth,
          visibleHeight: region.clientHeight, scrollTop: region.scrollTop,
          windowY: window.scrollY};
}"""


def mark_in_region(page) -> bool:
    """The selected mark lies inside the page region's visible box, both ways; a mark
    bigger than the box (a figure at 400% zoom) starts at its edge."""
    g = page.evaluate(REGION_GEOMETRY)

    def inside(start: float, size: float, visible: float) -> bool:
        if size > visible:
            return abs(start) <= 0.5
        return start >= -0.5 and start + size <= visible + 0.5

    return inside(g["top"], g["height"], g["visibleHeight"]) and inside(
        g["left"], g["width"], g["visibleWidth"]
    )


@pytest.mark.parametrize(
    "viewport",
    [NARROW, {"width": 1280, "height": 720}],
    ids=["320x640", "1280x720"],
)
def test_the_selected_mark_is_inside_the_page_region_and_the_window_stays_at_the_top(
    site, browser, job, viewport
):
    """Stacked, the page region starts below the window. app.js used to add a window term
    to the region's scroll, which scrolled it to its very end: the mark sat above the
    visible part. Side by side, the pane was as tall as the window while it starts under the
    header, so a low mark was below the window and the script moved the window (1280x720,
    the figure: 40 px). The mark must be inside the region, in the window when the pane is
    beside the decision, and the window must not move."""
    item = "?item=p1-e6"
    context, page = open_page(browser, site, viewport=viewport)
    page.goto(f"{site.base}/jobs/{job}/review{item}")
    wait_images(page)
    assert mark_in_region(page), page.evaluate(REGION_GEOMETRY)
    assert page.evaluate("window.scrollY") == 0
    if viewport["width"] >= 1024 and viewport["height"] >= 600:  # side by side, pane sticky
        edges = page.evaluate(
            "() => { const m = document.querySelector('.box.is-current').getBoundingClientRect();"
            " return [m.top, m.bottom, innerHeight]; }"
        )
        assert edges[0] >= 0 and edges[1] <= edges[2], edges
    # Scrolling the window down to the region shows the mark (nothing scrolls it away).
    page.locator(".page-scroll").scroll_into_view_if_needed()
    assert mark_in_region(page), page.evaluate(REGION_GEOMETRY)
    context.close()


def test_every_mark_is_a_link_of_at_least_24_css_px(site, browser, job):
    """On each page of the document, which has its own stylesheet of mark positions."""
    viewport = PHONE
    context, page = open_page(browser, site, viewport=viewport)
    found = {}
    for number in (1, 2):
        page.goto(f"{site.base}/jobs/{job}/review?accepted=1&page={number}")
        wait_images(page)
        if number == 1:  # a phone starts with the whole page in view; the choice is kept
            page.get_by_role("button", name="Zoom in").click()
        found[number] = page.eval_on_selector_all(
            ".box",
            "els => els.map(e => { const r = e.getBoundingClientRect();"
            " return [e.id, e.tagName, r.width, r.height, r.left, r.top]; })",
        )
    context.close()
    assert {n: len(boxes) for n, boxes in found.items()} == {1: 6, 2: 2}
    for boxes in found.values():
        small = [b for b in boxes if b[1] != "A" or b[2] < 24 or b[3] < 24]
        assert not small, small
    # The two marks of page 2 (a heading and an equation, apart on the page) do not overlap.
    (a, b) = found[2]
    assert a[4] + a[2] <= b[4] or b[4] + b[2] <= a[4] or a[5] + a[3] <= b[5] or b[5] + b[3] <= a[5]


def test_focus_moves_to_the_next_decisions_heading_after_each_decision(site, browser, job):
    context, page = open_page(browser, site)
    url = f"{site.base}/jobs/{job}/review"
    page.goto(url)
    page.get_by_role("button", name="Keep plain ω (equation 1)").click()
    page.wait_for_url(f"{url}?item=p1-e6")
    _wait_focus(page, "decision-title")
    status = page.get_by_role("status")
    assert "Saved: plain ω." in status.inner_text()
    described = page.locator("#decision-title").get_attribute("aria-describedby")
    assert described == "decision-notice question-step"
    context.close()


def _wait_focus(page, element_id: str, timeout_s: float = 5.0) -> None:
    """`autofocus` applies at the next rendering opportunity after load (poll from Python:
    the no-JS run cannot wait in the page)."""
    deadline = time.monotonic() + timeout_s
    while (focused := page.evaluate("document.activeElement.id")) != element_id:
        if time.monotonic() > deadline:
            raise AssertionError(f"focus is on #{focused!r}, not #{element_id}")
        time.sleep(0.05)


def test_the_whole_review_can_be_done_without_javascript(site, browser, job):
    context, page = open_page(browser, site, viewport=PHONE, javascript=False)
    url = f"{site.base}/jobs/{job}/review"
    page.goto(f"{site.base}/jobs/{job}")
    page.get_by_role("link", name=re.compile(r"^Answer \d+ questions?$")).click()
    assert page.locator("#decision-title").inner_text().startswith("Should the ω be bold here?")
    # Decision 1: the omega must be bold; the suggested fix is one button.
    page.get_by_role("button", name="Use bold ω in equation 1").click()
    page.wait_for_url(f"{url}?item=p1-e6")
    assert "Saved: bold ω." in page.get_by_role("status").inner_text()
    # Decision 2: write better alt text.
    page.get_by_text("Change the description").first.click()
    page.get_by_label("Alt text for figure 1").fill("A car drives along a road from a house.")
    page.get_by_role("button", name="Save changes (figure 1)").click()
    page.wait_for_url(f"{url}?item={GROUP}")
    # Decision 3: the group, one button for all three.
    page.get_by_role("button", name=re.compile("^Keep as headings at level 2")).click()
    page.wait_for_url(url)
    assert page.locator("#decision-title").inner_text() == "Every question is answered."
    assert page.get_by_role("link", name="Download the HTML file").is_visible()
    assert page.locator(".page-scroll .box-required").count() == 0
    review_page = page.url
    page.goto(f"{site.base}/jobs/{job}")
    assert page.locator("#job-status .status-badge").inner_text() == "Ready to compare"
    page.goto(review_page)
    # The optional checks still open without scripts.
    page.get_by_role("link", name=re.compile("^Optional items")).click()
    assert page.locator("#optional-checks, #item-p1-e5").first.is_visible()
    context.close()


def test_typing_a_fix_then_pressing_accept_keeps_the_fix_without_javascript(site, browser, job):
    """Accept and Save edit share a form; Accept used to drop what was typed and accept
    the proposal the screen flagged. Without JavaScript nothing restyles the buttons, so
    the server must refuse it."""
    context, page = open_page(browser, site, javascript=False)
    url = f"{site.base}/jobs/{job}/review"
    page.goto(url)
    page.locator("details.edit-box:has(#latex-p1-e2)").evaluate(
        "d => { d.open = true; }"
    )  # closed by default
    field = page.get_by_label("LaTeX for equation 1")
    field.fill(r"\boldsymbol{\omega}")
    page.get_by_role("button", name="Keep plain ω (equation 1)").click()
    summary = page.locator(".error-summary")
    assert "You changed the LaTeX." in summary.inner_text()
    assert page.get_by_label("LaTeX for equation 1").input_value() == r"\boldsymbol{\omega}"
    # Save edit is now the main (filled) button; Accept is not.
    save, accept = (
        page.get_by_role("button", name=n).evaluate("e => getComputedStyle(e).backgroundColor")
        for n in ("Save changes (equation 1)", "Keep plain ω (equation 1)")
    )
    assert accept != save
    page.get_by_role("button", name="Save changes (equation 1)").click()
    page.wait_for_url(f"{url}?item=p1-e6")
    assert "Saved: bold ω." in page.get_by_role("status").inner_text()
    context.close()
    result = site.job(job).result_json
    fix = next(f for f in result["fixes"] if f["element_id"] == "p1-e2")
    assert (fix["status"], fix["equation"]["latex"]) == ("edited", r"\boldsymbol{\omega}")


@pytest.fixture
def advised_bold_job(site, browser) -> str:
    """A fresh finished job whose heading group is "Solution", a run-in label of a worked
    example: the page advises bold text for it, so "Keep as headings" is the other choice."""
    output = review_output()
    for fix in output.result.fixes:
        if fix.group_key == GROUP and fix.heading is not None:
            fix.heading.text = "Solution"
    site.converter.output = output
    job_id = uploaded_job(site, browser, review_pdf(), name=LONG_NAME)
    site.converter.output = review_output()
    return job_id


def test_the_keys_stay_off_for_the_visit_where_the_browser_keeps_nothing(site, browser, job):
    context, page = open_page(browser, site)
    context.add_init_script(
        "Object.defineProperty(window, 'localStorage', "
        "{ get() { throw new DOMException('blocked', 'SecurityError'); } });"
    )
    url = f"{site.base}/jobs/{job}/review?item=p1-e2"
    page.goto(url)
    page.locator("#decision").get_by_role("link", name="Keyboard shortcuts").click()
    page.get_by_label("Use keyboard shortcuts").uncheck()
    page.goto(url)
    page.locator("#decision-title").focus()
    page.keyboard.press("p")  # with the keys on it would say there is no previous question
    page.wait_for_timeout(300)
    assert page.locator("#decision-notice").inner_text() == ""
    page.locator("#decision").get_by_role("link", name="Keyboard shortcuts").click()
    assert not page.get_by_label("Use keyboard shortcuts").is_checked()
    context.close()


def test_a_picture_that_does_not_load_offers_nothing_to_enlarge(site, browser, job):
    """The equation's and the figure's: both say so, and lose the link that would open it."""
    context, page = open_page(browser, site)
    page.route(re.compile(r"/regions/|/crops?/"), lambda route: route.abort())
    for item in ("p1-e2", "p1-e6"):
        page.goto(f"{site.base}/jobs/{job}/review?item={item}")
        page.get_by_text("This picture did not load.").wait_for()
        assert not page.locator("#decision a[data-enlarge]").count(), item
    context.close()


def test_keyboard_shortcuts_are_on_by_default_listed_in_view_and_never_fire_while_typing(
    site, browser, job, advised_bold_job
):
    context, page = open_page(browser, site)
    url = f"{site.base}/jobs/{job}/review"
    page.goto(url)
    # On for someone who never chose. The question leads to the switch and the keys, in view.
    page.locator("#decision").get_by_role("link", name="Keyboard shortcuts").click()
    assert page.get_by_label("Use keyboard shortcuts").is_checked()
    assert page.locator("#shortcuts .keys").is_visible()
    page.goto(url)
    page.locator("details.edit-box:has(#latex-p1-e2)").evaluate(
        "d => { d.open = true; }"
    )  # closed by default
    field = page.get_by_label("LaTeX for equation 1")
    field.focus()
    page.keyboard.type("n a p")
    assert page.url == url and "n a p" in field.input_value()
    page.locator("#decision-title").focus()
    page.keyboard.press("Shift+N")  # a held modifier is not a shortcut
    page.keyboard.press("Control+n")
    assert page.url == url
    # A key with nothing to act on says so, in the line the saved notice uses.
    page.keyboard.press("p")
    status = page.locator("#decision-notice")
    page.wait_for_function(
        "() => document.querySelector('#decision-notice').textContent.includes('no previous')"
    )
    assert page.url == url and status.get_attribute("role") == "status"
    page.keyboard.press("n")
    page.wait_for_url(re.compile(r"item=p1-e6"))
    wait_images(page)
    assert page.evaluate("document.activeElement.id") == "decision-title"  # the new card's heading
    page.keyboard.press("p")
    page.wait_for_url(re.compile(r"item=p1-e2"))
    wait_images(page)
    assert page.evaluate("document.activeElement.id") == "decision-title"
    page.keyboard.press("e")
    assert page.evaluate("document.activeElement.id") == "latex-p1-e2"
    # The same switch turns them off, and a reload keeps it off.
    page.goto(f"{url}/list")
    page.get_by_text("Keyboard shortcuts", exact=True).click()
    page.get_by_label("Use keyboard shortcuts").uncheck()
    page.reload()
    assert not page.get_by_label("Use keyboard shortcuts").is_checked()
    page.goto(f"{url}?item=p1-e2")
    page.locator("#decision-title").focus()
    page.keyboard.press("n")
    page.wait_for_timeout(300)
    assert "item=p1-e6" not in page.url
    # A decides nothing: focus goes to the main answer, here the one the page advises, and the
    # status line says how to choose it.
    page.goto(f"{url}/list")
    page.get_by_text("Keyboard shortcuts", exact=True).click()
    page.get_by_label("Use keyboard shortcuts").check()
    group_url = f"{site.base}/jobs/{advised_bold_job}/review?item={GROUP}"
    page.goto(group_url)
    bold = page.get_by_role("button", name=re.compile("^Make bold text"))
    page.locator("#decision-title").focus()
    page.keyboard.press("a")
    page.wait_for_function(
        "() => document.querySelector('#decision-notice').textContent.includes('Press Enter')"
    )
    assert page.url == group_url
    assert bold.evaluate("e => e === document.activeElement")
    context.close()

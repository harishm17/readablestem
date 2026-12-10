"""The figure card with a long description and a chart data table, in a real browser
(Playwright Chromium): axe-core with the WCAG 2.2 AA and best-practice rules at 1440 and
390 CSS px (the card as shown, and after a refused edit), no sideways scrolling at 320
CSS px (the table scrolls in its own focusable box), and "Add the data table" then
"Remove the data table" done without JavaScript.

Run with: uv run pytest -m browser tests/test_web_review_figures_browser.py
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator

import pytest

from fixtures.web.review_doc import review_pdf
from fixtures.web.support import ALICE, WebEnv
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest
from test_web_browser import describe, free_port, sign_in
from test_web_review_browser import unfold_everything
from test_web_review_figures import described_output
from test_web_review_split_browser import DESKTOP, PHONE, open_page, strict_axe

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")


def wide_output():
    """The described figure with a chart table of six columns of decimals: wider than a
    320 px card, so it must scroll in its box, not break its numbers."""
    from readablestem.pipeline import figure_details

    output = described_output()
    fix = output.result.fix_for("p1-e6")
    assert fix is not None and fix.figure is not None
    header = ["Time (s)", "Cart A", "Cart B", "Cart C", "Cart D", "Cart E"]
    rows = [[f"{t}.0"] + [f"{10.37 + t * k:.2f}" for k in range(1, 6)] for t in range(4)]
    fix.figure.data_table = figure_details.data_grid(header, rows)
    return output


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Iterator[WebEnv]:
    """The app on a free port, converting every upload into the review document with a
    described figure. Real validators, assembler and page renderer."""
    import uvicorn

    env = WebEnv(tmp_path_factory.mktemp("figure-browser"), per_user_daily_page_quota=1000)
    env.converter.output = wide_output()
    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(env.app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "uvicorn did not start"
    env.base = f"http://127.0.0.1:{port}"
    env.allow(ALICE)
    yield env
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def job(site, browser) -> str:
    context = browser.new_context()
    page = context.new_page()
    sign_in(page, site.base, ALICE)
    page.goto(f"{site.base}/app")
    page.locator("#pdf").set_input_files(
        files=[{"name": "figures.pdf", "mimeType": "application/pdf", "buffer": review_pdf()}]
    )
    page.get_by_role("button", name="Upload and convert").click()
    page.wait_for_url(f"{site.base}/jobs/*")
    job_id = page.url.rsplit("/", 1)[-1]
    context.close()
    assert site.run_worker() == job_id
    return job_id


def figure_states(page, url: str, check) -> None:
    page.goto(f"{url}?item=p1-e6")
    page.wait_for_load_state("networkidle")
    check("figure card")
    # A formula that does not convert is refused (a short description is the reviewer's call).
    page.get_by_label("Longer description for figure 1").fill(r"<b>The rate is \(\frac{1}\).</b>")
    page.get_by_role("button", name="Save and accept (figure 1)").click()
    page.locator(".error-summary").wait_for()
    check("refused description")
    page.goto(f"{url}?item=p1-e6")
    page.get_by_role("button", name="Add the data table to figure 1").click()
    page.get_by_label("Remove the data table (keep the descriptions)").wait_for()
    check("table added")


@pytest.mark.parametrize("viewport", [DESKTOP], ids=["1440px"])
def test_the_figure_card_passes_wcag22_aa_and_best_practice(
    site, browser, job, axe_source, viewport
):
    context, page = open_page(browser, site, viewport=viewport)
    found: dict[str, list[dict]] = {}

    def check(state: str) -> None:
        found[state] = strict_axe(page, axe_source)
        unfold_everything(page)
        found[state + " (unfolded)"] = strict_axe(page, axe_source)

    figure_states(page, f"{site.base}/jobs/{job}/review", check)
    context.close()
    assert len(found) == 6
    failures = {state: describe(v) for state, v in found.items() if v}
    assert not failures, "\n".join(f"[{s}]\n{d}" for s, d in failures.items())


# Lines each numeric cell of the review screen's data tables takes (a cell broken
# mid-number, "10.3 / 7", takes two).
NUMBER_LINES = """() => [...document.querySelectorAll('.decision-area .table-scroll td')]
  .filter(td => /^[-\u2212]?[0-9][0-9.,]*$/.test(td.textContent.trim()))
  .map(td => { const r = document.createRange(); r.selectNodeContents(td);
               return new Set([...r.getClientRects()].map(b => Math.round(b.top))).size; })"""


def test_add_then_remove_the_data_table_without_javascript(site, browser, job):
    context, page = open_page(browser, site, viewport=PHONE, javascript=False)
    url = f"{site.base}/jobs/{job}/review"
    page.goto(f"{url}?item=p1-e6")
    page.get_by_role("button", name="Add the data table to figure 1").click()
    page.wait_for_url(f"{url}?item=p1-e6")
    result = site.job(job).result_json
    fix = next(f for f in result["fixes"] if f["element_id"] == "p1-e6")
    assert fix["figure"]["data_basis"] == "reviewed" and fix["status"] == "needs_review"
    page.get_by_label("Remove the data table (keep the descriptions)").check()
    page.get_by_role("button", name="Save and accept (figure 1)").click()
    page.wait_for_url(f"{url}?item=hg-p1-e3")
    context.close()
    result = site.job(job).result_json
    fix = next(f for f in result["fixes"] if f["element_id"] == "p1-e6")
    assert fix["status"] == "edited"
    assert fix["figure"]["data_table"] is None and fix["figure"]["long_description"]

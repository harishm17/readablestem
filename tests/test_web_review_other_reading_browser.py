"""The other reading of a typed equation in a real browser (Playwright Chromium).

- axe-core (WCAG 2.2 AA and best practice, target size included) on the card with the other
  reading, at 1440 and 390 CSS px;
- the buttons are reached and pressed from the keyboard alone, in the page's tab order (before
  the edit box), and nothing is selected before one is pressed;
- every button is at least 44 x 44 CSS px, also at 320 CSS px, with no sideways scrolling;
- pressing one saves it as an edit, announced in the status region, and it can be undone;
- forced-colors keeps a visible border on the buttons.

Run with: uv run pytest -m browser tests/test_web_review_other_reading_browser.py
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator

import pytest

from fixtures.web.review_doc import review_pdf
from fixtures.web.support import ALICE, WebEnv
from test_web_browser import axe_source as axe_source
from test_web_browser import browser as browser
from test_web_browser import describe, free_port, sign_in
from test_web_review_other_reading import ID, reader_output
from test_web_review_split_browser import (
    DESKTOP,
    LONG_NAME,
    PHONE,
    open_page,
    strict_axe,
    wait_images,
)

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Iterator[WebEnv]:
    import uvicorn

    env = WebEnv(
        tmp_path_factory.mktemp("other-reading-browser"),
        per_user_daily_page_quota=1000,
    )
    env.converter.output = reader_output("X + y = 3")  # two symbols differ: chips too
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
        files=[{"name": LONG_NAME, "mimeType": "application/pdf", "buffer": review_pdf()}]
    )
    page.get_by_role("button", name="Upload and convert").click()
    page.wait_for_url(f"{site.base}/jobs/*")
    job_id = page.url.rsplit("/", 1)[-1]
    context.close()
    assert site.run_worker() == job_id
    return job_id


def open_card(page, site, job: str) -> None:
    page.goto(f"{site.base}/jobs/{job}/review?item={ID}")
    wait_images(page)
    page.get_by_role("button", name="Use version B").wait_for()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1440px", "390px"])
def test_the_card_with_the_other_reading_passes_axe(site, browser, job, axe_source, viewport):
    context, page = open_page(browser, site, viewport=viewport)
    open_card(page, site, job)
    violations = strict_axe(page, axe_source)
    context.close()
    assert not violations, describe(violations)

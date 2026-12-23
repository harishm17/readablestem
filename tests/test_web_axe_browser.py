"""axe-core in a real browser (Playwright Chromium) on pages that are only scanned: one
registry of states, each with the site it needs, its address, who looks at it, the colour
scheme and the width, and what to wait for before the scan.

A state that takes a walk through the page (a click, a keystroke, a decision) before the scan is
a flow and sits in the browser file of its area.

Run with: uv run pytest -m browser tests/test_web_axe_browser.py
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from fixtures.web.live import live_site, uploaded_job
from fixtures.web.review_doc import GROUP, review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import axe_violations, describe, sign_in
from test_web_browser import browser as browser  # fixture, re-exported for pytest
from test_web_review_browser import sideways_overflow
from test_web_review_split_browser import LONG_NAME, strict_axe, wait_images

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

WIDE = {"width": 1280, "height": 900}
OFFICES = {"width": 1280, "height": 800}
PHONE = {"width": 375, "height": 800}

# The sites a state can ask for: the settings, and what the converter makes of an upload.
SITES: dict[str, tuple[dict, Callable | None]] = {
    "plain": ({}, None),
    "review": ({"per_user_daily_page_quota": 1000}, review_output),
}


def shoot(page, name: str, viewport: dict | None) -> None:
    """Set A11Y_SHOTS to a directory to also write a screenshot of each state."""
    folder = os.environ.get("A11Y_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        width = (viewport or {}).get("width", "default")
        page.screenshot(path=str(Path(folder) / f"{name}-{width}.png"), full_page=True)


def no_overflow(page) -> None:
    assert sideways_overflow(page) <= 0, f"{sideways_overflow(page)}px wider than the view"


def exam_hint(page) -> None:
    """A file named like an exam is chosen: the hint shows."""
    page.set_input_files(
        "#pdf", [{"name": "Midterm2.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"}]
    )
    expect(page.locator("#exam-hint")).to_contain_text("says “midterm”")


def exam_job_page(page) -> None:
    page.wait_for_load_state("networkidle")
    expect(page.locator("#job-exam")).to_contain_text("Not an exam or quiz")


def group_card(page) -> None:
    wait_images(page)
    images = page.locator(".group-crops img")
    assert images.count() == 3
    for i in range(3):
        assert images.nth(i).evaluate("img => img.complete && img.naturalWidth > 0")
    expect(page.locator(".group-fact")).to_contain_text("Suggested: keep them as headings.")
    no_overflow(page)


@dataclass(frozen=True)
class State:
    url: str  # "{job}" is the id of a job uploaded for this state
    site: str = "plain"
    signed_in: bool = False
    scheme: str = "light"
    viewport: dict | None = None
    axe: Callable = strict_axe  # the rules to run: `strict_axe` or `axe_violations`
    ready: Callable = field(default=lambda page: None)  # what to wait for and check first


def public_page(path: str, scheme: str) -> pytest.ParameterSet:
    return pytest.param(
        State(path, viewport=OFFICES, scheme=scheme, ready=no_overflow), id=f"{path}-1280-{scheme}"
    )


STATES = [
    pytest.param(State("/demo", scheme="dark", axe=axe_violations), id="demo-dark"),
    public_page("/demo/compare", "light"),
    public_page("/demo/compare", "dark"),
    pytest.param(
        State("/demo/compare", viewport={"width": 320, "height": 800}, ready=no_overflow),
        id="/demo/compare-320",
    ),
    public_page("/for-accessibility-offices", "light"),
    public_page("/for-accessibility-offices", "dark"),
    public_page("/guides/ada-title-ii-stem-course-materials", "light"),
    public_page("/guides/ada-title-ii-stem-course-materials", "dark"),
    public_page("/help/review", "light"),
    public_page("/help/review", "dark"),
    pytest.param(
        State("/app", "review", signed_in=True, viewport=WIDE, ready=exam_hint),
        id="upload-form-with-the-exam-hint-1280",
    ),
    pytest.param(
        State("/app", "review", signed_in=True, viewport=PHONE, ready=exam_hint),
        id="upload-form-with-the-exam-hint-375",
    ),
    pytest.param(
        State("/jobs/{job}", "review", signed_in=True, viewport=WIDE, ready=exam_job_page),
        id="job-page-of-a-normal-document-1280",
    ),
    pytest.param(
        State("/jobs/{job}", "review", signed_in=True, viewport=PHONE, ready=exam_job_page),
        id="job-page-of-a-normal-document-375",
    ),
    pytest.param(
        State(
            f"/jobs/{{job}}/review?item={GROUP}", "review", True, viewport=WIDE, ready=group_card
        ),
        id="group-card-1280",
    ),
    pytest.param(
        State(
            f"/jobs/{{job}}/review?item={GROUP}", "review", True, viewport=PHONE, ready=group_card
        ),
        id="group-card-375",
    ),
]


@pytest.fixture(scope="module")
def sites(tmp_path_factory) -> Iterator[Callable[[str], WebEnv]]:
    """Each site a state asks for, started on first use and stopped after the module."""
    with ExitStack() as stack:
        started: dict[str, WebEnv] = {}

        def get(name: str) -> WebEnv:
            if name not in started:
                settings, output = SITES[name]
                env = WebEnv(tmp_path_factory.mktemp(f"axe-{name}"), **settings)
                started[name] = stack.enter_context(
                    live_site(env, output=output() if output else None)
                )
            return started[name]

        yield get


@pytest.mark.parametrize("state", STATES)
def test_the_page_passes_axe(request, sites, browser, axe_source, state: State):
    site = sites(state.site)
    url = state.url
    if "{job}" in url:
        url = url.replace("{job}", uploaded_job(site, browser, review_pdf(), name=LONG_NAME))
    # bypass_csp only so axe can be injected; test_web_browser.py checks the CSP itself.
    options: dict = {"bypass_csp": True, "color_scheme": state.scheme}
    if state.viewport:
        options["viewport"] = state.viewport
    context = browser.new_context(**options)
    page = context.new_page()
    if state.signed_in:
        sign_in(page, site.base, ALICE)
    response = page.goto(site.base + url)
    assert response is not None and response.status == 200
    state.ready(page)
    violations = state.axe(page, axe_source)
    shoot(page, request.node.callspec.id.replace("/", "_"), state.viewport)
    context.close()
    assert not violations, f"{url}: {describe(violations)}"

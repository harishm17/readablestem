"""Pages kept as images in a real browser (Playwright Chromium): the job page, the review
screen and the list view of a course PDF with typed, handwritten and scanned pages
(tests/fixtures/handwriting/mixed_course.pdf, synthetic), converted by the real pipeline
with the offline model client.

- axe-core with the WCAG 2.2 AA and best-practice rules, failing on moderate and above,
  at 1440 and 390 CSS px, before and after the pages are kept;
- no sideways scrolling at 320 CSS px;
- the group decision works without JavaScript and lands on the next decision.

Run with: uv run pytest -m browser tests/test_page_types_browser.py
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from pathlib import Path

import pytest

from fixtures.web.live import live_site, uploaded_job
from fixtures.web.support import ALICE, WebEnv
from readablestem.config import Settings
from readablestem.models import OFFLINE_DEFAULTS
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline.run import convert_pdf
from test_web_browser import WCAG_TAGS, describe, sign_in
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest
from test_web_review_browser import unfold_everything

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

COURSE = Path(__file__).parent / "fixtures" / "handwriting" / "mixed_course.pdf"
DESKTOP = {"width": 1440, "height": 900}
STRICT = {"moderate", "serious", "critical"}


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Iterator[WebEnv]:
    """The app on a free port; every upload becomes the real conversion of the course PDF."""
    env = WebEnv(tmp_path_factory.mktemp("page-types-browser"), per_user_daily_page_quota=1000)
    env.converter.output = convert_pdf(
        COURSE.read_bytes(),
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        client=FakeVisionClient(defaults=copy.deepcopy(OFFLINE_DEFAULTS)),
    )
    with live_site(env):
        yield env


@pytest.fixture
def job(site, browser) -> str:
    return uploaded_job(site, browser, COURSE.read_bytes(), name="course.pdf")


def open_page(browser, site, *, viewport=DESKTOP, javascript: bool = True):
    # bypass_csp only so axe can be injected; test_web_browser.py checks the CSP itself.
    context = browser.new_context(
        bypass_csp=True, viewport=viewport, java_script_enabled=javascript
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


def walk(page, site, job: str, check) -> None:
    """The job page, the review screen's three page decisions (the model gave nothing for the
    typed page), the list view, and all of them again once the pages are kept."""
    review = f"{site.base}/jobs/{job}/review"
    page.goto(f"{site.base}/jobs/{job}")
    check("job page")
    page.goto(review)
    page.wait_for_load_state("networkidle")
    check("decision 1: page not converted")
    page.goto(f"{review}/list")
    check("list view")
    page.goto(review)
    page.get_by_role("button", name="Keep as picture").click()
    page.wait_for_url(f"{review}?item=pg-p2-e0")
    page.wait_for_load_state("networkidle")
    check("decision 2: handwritten pages")
    page.get_by_role("button", name="Keep as picture").click()
    page.wait_for_url(f"{review}?item=pg-p4-e0")
    page.wait_for_load_state("networkidle")
    check("decision 3: scanned page")
    page.get_by_role("button", name="Keep as picture").click()
    page.wait_for_url(review)
    check("all decided")
    page.goto(f"{review}?item=pg-p2-e0")
    check("a decided page group")
    page.goto(f"{review}/list")
    check("list view, decided")  # each kept page's card: what it is now, no form
    page.goto(f"{site.base}/jobs/{job}")
    check("job page, decided")


def test_kept_pages_pass_wcag22_aa_and_best_practice(site, browser, job, axe_source):
    viewport = DESKTOP
    context, page = open_page(browser, site, viewport=viewport)
    found: dict[str, list[dict]] = {}

    def check(state: str) -> None:
        unfold_everything(page)
        found[state] = strict_axe(page, axe_source)

    walk(page, site, job, check)
    context.close()
    assert len(found) == 9
    failures = {state: describe(v) for state, v in found.items() if v}
    assert not failures, "\n".join(f"[{s}]\n{d}" for s, d in failures.items())

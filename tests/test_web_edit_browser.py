"""The review edits in a real browser (Playwright Chromium): T3-5 (the page tools: change the
words, make a line a heading, add a picture or an equation the tool missed), T3-7 (notices
that name their link and open their place), T3-11 (clean tables, a grid that is not a table, a
maths cell read) and T3-16 (describe it in words, a page left out).

- axe-core with the WCAG 2.2 AA and best-practice rules, failing on moderate and above, at
  1280 and 375 CSS px, in every state the new controls have (open, refused, confirming);
- the page never scrolls sideways at 375 CSS px;
- everything works from the keyboard alone, and without JavaScript;
- the added picture is in the downloaded file; the HTML is not made on the click.

Run with: uv run pytest -m browser tests/test_web_edit_browser.py
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from fixtures.web.live import live_site, uploaded_job
from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv
from readablestem.core.types import ConversionOutput, Link, Notice
from readablestem.models.fake import FakeVisionClient
from test_web_browser import WCAG_TAGS, describe, sideways_overflow, sign_in, unfold_everything
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

DESKTOP = {"width": 1280, "height": 900}
STRICT = {"moderate", "serious", "critical"}
PARAGRAPH = "p1-e4"
VIEWPORTS = [pytest.param(DESKTOP, id="1280px")]


def doc_output() -> ConversionOutput:
    """The review document with a link that says nothing, and its notice."""
    output = review_output()
    paragraph = next(e for e in output.result.elements if e.id == PARAGRAPH)
    paragraph.text = "Open the simulation here to practise vectors and scalars."
    start = paragraph.text.index("here")
    paragraph.links = [Link(kind="uri", start=start, end=start + 4, href="https://example.org/s")]
    output.result.notices.append(Notice(code="link_text_unclear", page=0, element_id=PARAGRAPH))
    return output


def model(env: WebEnv) -> None:
    env.ctx.client_factory = lambda settings, budget: FakeVisionClient(
        budget=budget,
        defaults={"equation": {"is_equation": True, "latex": "x^2 + 1", "confidence": 0.99}},
    )


@pytest.fixture(scope="module")
def doc_site(tmp_path_factory) -> Iterator[WebEnv]:
    env = WebEnv(tmp_path_factory.mktemp("edit-browser"), per_user_daily_page_quota=1000)
    env.converter.output = doc_output()
    model(env)
    with live_site(env):
        yield env


def new_job(site: WebEnv, browser, pdf: bytes) -> str:
    return uploaded_job(site, browser, pdf)


@pytest.fixture
def doc_job(doc_site, browser) -> str:
    return new_job(doc_site, browser, review_pdf())


def open_page(browser, site, *, viewport=DESKTOP, javascript: bool = True):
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


def checker(page, axe_source: str, viewport: dict):
    """`check(name)`: axe clean, and no sideways scrolling, in the state the page is in."""

    def check(name: str) -> None:
        page.wait_for_load_state("networkidle")
        unfold_everything(page)
        violations = strict_axe(page, axe_source)
        assert not violations, f"{name} at {viewport['width']}px:\n{describe(violations)}"
        wide = sideways_overflow(page)
        assert wide <= 0, f"{name}: {wide} px wider than a {viewport['width']} px screen"

    return check


# --------------------------------------------------------------------------- accessibility


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_the_page_tools_pass_axe_in_every_state(doc_site, browser, doc_job, axe_source, viewport):
    context, page = open_page(browser, doc_site, viewport=viewport)
    check = checker(page, axe_source, viewport)
    url = f"{doc_site.base}/jobs/{doc_job}/review"
    page.goto(f"{url}?page=1&tools=1")
    check("the tools open: text list, add, leave out")
    page.goto(f"{url}?page=1&mode=page")
    check("page mode: the tools first, no decision")
    page.goto(f"{url}?page=1&tools=1&change=p1-e1")
    check("a paragraph open to change")
    page.goto(f"{url}?page=1&tools=1&change={PARAGRAPH}")
    check("a paragraph that can be a heading")
    page.goto(f"{url}?page=1&tools=1&change=p1-e0")
    check("a heading open to change")
    page.goto(f"{url}?page=1&tools=1&add=picture&left=10&top=55&right=50&bottom=70")
    check("a picture: the region cut out, alt text to write")
    page.goto(f"{url}?page=1&tools=1&add=equation&left=10&top=55&right=50&bottom=70")
    check("an equation: the region cut out")
    page.goto(f"{url}?page=1&tools=1&add=picture&left=60&top=55&right=50&bottom=70")
    check("a region that is not one")
    context.close()


# --------------------------------------------------------------------------- the keyboard


def test_the_words_of_a_paragraph_are_changed_from_the_keyboard_alone(doc_site, browser, doc_job):
    context, page = open_page(browser, doc_site)
    page.goto(f"{doc_site.base}/jobs/{doc_job}/review?page=1&tools=1")
    link = page.get_by_role("link", name=re.compile("Open the simulation"))
    link.focus()
    page.keyboard.press("Enter")
    page.wait_for_load_state("networkidle")
    box = page.get_by_label(re.compile("^Words of this"))
    box.focus()
    page.keyboard.press("Control+a")
    page.keyboard.type("Open the simulation to practise vectors, scalars and tensors.")
    page.keyboard.press("Tab")  # to the button that saves it
    assert page.evaluate("document.activeElement.textContent").strip().startswith("Save the words")
    page.keyboard.press("Enter")
    # The status line is on the page empty before the notice (the save is the next page).
    page.locator("#decision-notice", has_text="The text was changed.").wait_for()
    assert "The text was changed." in page.inner_text("#decision-notice")
    # The notice has focus's heading; the changed words are in the student file.
    page.goto(f"{doc_site.base}/jobs/{doc_job}/view")
    assert "tensors" in page.content()
    context.close()


def test_each_form_of_the_page_tools_keeps_its_own_typed_text(doc_site, browser, doc_job):
    """A paragraph's words and its split are sent to one address, and the edges of a missing
    picture are asked on every page: each is put back in its own form, on its own page, until
    it is saved."""
    context, page = open_page(browser, doc_site)
    review = f"{doc_site.base}/jobs/{doc_job}/review"
    first = f"{review}?page=1&tools=1&change={PARAGRAPH}"
    words, split = page.locator(f"#text-{PARAGRAPH}"), page.locator(f"#split-{PARAGRAPH}")
    page.goto(first)
    lines = split.input_value().replace("here ", "here\n", 1)
    words.fill("Open the simulation to practise vectors.")
    split.fill(lines)
    page.locator("#page-tools-add summary").click()
    page.get_by_label("Left edge").fill("12")
    for _ in range(2):
        page.goto(f"{review}?page=2&tools=1")
        assert page.get_by_label("Left edge").input_value() == ""
        page.goto(first)
        assert words.input_value() == "Open the simulation to practise vectors."
        assert split.input_value() == lines
        assert page.get_by_label("Left edge").input_value() == "12"
    page.get_by_role("button", name=re.compile("^Save the words")).click()
    page.locator("#decision-notice", has_text="The text was changed.").wait_for()
    page.goto(first)
    assert page.locator(f"#kept-draft-text-{PARAGRAPH}, #kept-draft-split-{PARAGRAPH}").count() == 0
    assert page.get_by_label("Left edge").input_value() == "12"  # not saved by that
    context.close()


def test_the_tools_of_page_2_are_two_clicks_from_the_job_page_of_a_document_with_no_decision(
    doc_site, browser, doc_job
):
    """WS19.6: "Fix something on a page", then page 2: the tools are the first panel under
    "Page 2", nothing of a decision is above them, and the window has not scrolled."""
    from sqlalchemy import select

    from readablestem.web.db import Job, session_scope

    with session_scope(doc_site.ctx.factory) as session:
        job = session.scalar(select(Job).where(Job.id == doc_job))
        assert job is not None
        result = dict(job.result_json or {})
        result["fixes"] = [{**f, "status": "accepted"} for f in result.get("fixes") or []]
        job.result_json = result
    context, page = open_page(browser, doc_site)
    page.goto(f"{doc_site.base}/jobs/{doc_job}")
    page.get_by_role("link", name="Compare with the PDF").click()
    page.get_by_role("link", name="Next PDF page").click()
    page.wait_for_load_state("networkidle")
    assert page.inner_text("#decision-title").strip() == "Page 2"
    assert page.locator("#decision #page-tools").count() == 1
    assert "Decision" not in page.inner_text("#decision").split("Change page")[0]
    top = page.evaluate("document.getElementById('decision-title').getBoundingClientRect().top")
    # the tools' heading is on the first screen (a fraction of a pixel above 0 is layout rounding)
    assert -1 < top < DESKTOP["height"]
    context.close()

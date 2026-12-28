"""The job page in a real browser (Playwright Chromium): every state passes axe (WCAG 2.2
AA and best practice, moderate and above) at 1280 CSS px, reflows at 320 px, updates its
steps with htmx without touching the live region,
and works without JavaScript (the draft question, the language control).

Run with: uv run pytest -m browser tests/test_web_job_page_browser.py
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest

from fixtures.web.live import live_site, uploaded_job
from fixtures.web.support import ALICE, PNG, WebEnv, as_current, fake_output, make_pdf
from readablestem.core.types import ConversionOutput, Notice, SourceFacts, Status
from readablestem.web.db import Job, JobStatus, session_scope, utcnow
from test_web_axe_browser import shoot
from test_web_browser import WCAG_TAGS, describe, sign_in
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest
from test_web_review_browser import sideways_overflow

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

WIDE = {"width": 1280, "height": 900}
NARROW = {"width": 320, "height": 640}
PHONE = {"width": 375, "height": 800}
STRICT = {"moderate", "serious", "critical"}
LONG_NAME = "Physics_Unit_2_Vectors_and_Scalars_Teacher_Edition_With_Worked_Examples_FINAL.pdf"


def card_output() -> ConversionOutput:
    """The fake result with what the job page shows from a real one: source facts, a
    notice of each kind, an equation whose text layer loses its power, a detected
    language."""
    output = fake_output()
    result = output.result
    result.elements[3].text = "x2 + 1 = 0 and a long run of maths to wrap: " + "abcdefgh" * 12
    result.elements[3].reasons = ["superscript"]
    result.source_facts = SourceFacts(
        tagged=False, images=1, equations=3, equations_flattened=1, bold_maths_letters=2, links=1
    )
    result.lang_source = "detected"
    result.notices = [
        Notice(code="lang_detected"),
        Notice(code="footnote", page=0, count=2, review="none"),
        Notice(code="colour_only", page=0, element_id="p1-e4"),
    ]
    output.crops["p1-e3"] = PNG
    return output


def ready_output() -> ConversionOutput:
    output = card_output()
    for fix in output.result.fixes:
        if fix.pending:
            fix.status = Status.REJECTED if fix.status is Status.ABSTAINED else Status.ACCEPTED
            fix.reviewed = True
    return output


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Iterator[WebEnv]:
    from readablestem.pipeline import assemble

    patch = pytest.MonkeyPatch()
    # The file is made again from the stored result on first use and by the language control;
    # the fake result's file is a stub, so the page made from it is one too (with a body: the
    # Word and EPUB files are made from it).
    patch.setattr(
        assemble,
        "render_html",
        lambda **kw: as_current(
            f'<html lang="{kw["lang"]}"><head><title>Kinematics</title></head>'
            "<body><main><h1>Kinematics</h1><p>Text.</p></main></body></html>"
        ),
    )
    env = WebEnv(tmp_path_factory.mktemp("job-browser"), per_user_daily_page_quota=1000)
    with live_site(env):
        yield env
    patch.undo()


def upload(site, browser, *, javascript: bool = True) -> str:
    return uploaded_job(
        site, browser, make_pdf(1), name=LONG_NAME, javascript=javascript, convert=False
    )


def finished(site, browser, output: ConversionOutput) -> str:
    site.converter.output = output
    job_id = upload(site, browser)
    assert site.run_worker() == job_id
    return job_id


def running(site, browser) -> str:
    job_id = upload(site, browser)
    set_progress(site, job_id, equations=(14, 21))
    return job_id


def set_progress(site, job_id: str, **stages) -> None:
    progress = {
        "stages": {
            "layout": {"stage": "layout", "done": 1, "total": 1,
                       "counts": {"equation": 21, "figure": 7, "heading": 52}},
            **{
                name: {"stage": name, "done": done, "total": total, "counts": {}}
                for name, (done, total) in stages.items()
            },
        }
    }  # fmt: skip
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.status = JobStatus.RUNNING
        job.started_at = utcnow()
        job.lease_until = utcnow() + timedelta(minutes=5)
        job.attempts = 1
        job.progress_json = progress


def finish(site, job_id: str) -> None:
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.status = JobStatus.QUEUED
        job.progress_json = None
    assert site.run_worker() == job_id


@pytest.fixture(scope="module")
def jobs(site, browser) -> dict[str, str]:
    """One job per state of the page."""
    return {
        "decisions": finished(site, browser, card_output()),
        "ready": finished(site, browser, ready_output()),
        "running": running(site, browser),
    }


def open_page(browser, site, *, viewport=WIDE, javascript: bool = True):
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


PAGES = [
    ("decisions", "/jobs/{id}"),
    ("decisions", "/jobs/{id}/draft"),
    ("ready", "/jobs/{id}"),
    ("running", "/jobs/{id}"),
]


@pytest.mark.parametrize(("state", "path"), PAGES, ids=[f"{s}{p[9:]}" for s, p in PAGES])
def test_every_state_passes_axe(site, browser, jobs, axe_source, state, path):
    viewport = WIDE
    context, page = open_page(browser, site, viewport=viewport)
    response = page.goto(site.base + path.replace("{id}", jobs[state]))
    assert response is not None and response.status == 200
    violations = strict_axe(page, axe_source)
    context.close()
    assert not violations, describe(violations)


@pytest.mark.parametrize(("state", "path"), PAGES, ids=[f"{s}{p[9:]}" for s, p in PAGES])
def test_every_state_reflows_at_320_css_px(site, browser, jobs, state, path):
    """WCAG 1.4.10: no sideways scrolling of the page (the compare table may
    scroll inside its own box)."""
    context, page = open_page(browser, site, viewport=NARROW)
    page.goto(site.base + path.replace("{id}", jobs[state]))
    width = page.evaluate(
        "[document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    context.close()
    assert width[0] <= width[1], f"{state} {path}: {width[0]} px wide in a {width[1]} px view"


@pytest.mark.parametrize("on", ["Skip to main content", "Cancel"])
def test_a_job_that_finishes_while_its_page_is_open_becomes_the_finished_page(
    site, browser, axe_source, on
):
    """No navigation: the heading, the finished body and the title replace the waiting ones, the
    waiting-only link is gone, the focus stays where it was, or goes to the status when the
    control it was on is replaced, and the swapped page passes axe."""
    job_id = upload(site, browser)
    set_progress(site, job_id, equations=(1, 21))
    context, page = open_page(browser, site)
    page.goto(f"{site.base}/jobs/{job_id}")
    page.get_by_role("button" if on == "Cancel" else "link", name=on).focus()
    kept = on == "Skip to main content"  # outside what is swapped
    focused = "document.activeElement." + ("outerHTML" if kept else "id")
    expected = page.evaluate(focused) if kept else "job-status-region"
    navigations: list[str] = []
    page.on(
        "framenavigated",  # the page itself, not the small student page in its frame
        lambda frame: navigations.append(frame.url) if frame == page.main_frame else None,
    )
    site.converter.output = card_output()
    finish(site, job_id)
    page.get_by_role("link", name="Answer 3 questions").wait_for(timeout=15000)
    # The title and the focus change together, once the swapped body has settled.
    expect(page).to_have_title("Needs review: SECRET-HEADING Kinematics | ReadableSTEM")
    assert page.get_by_role("button", name="Cancel").count() == 0
    assert page.locator("h1").inner_text() == "SECRET-HEADING Kinematics"
    assert page.evaluate(focused) == expected
    assert navigations == []
    assert not strict_axe(page, axe_source)
    context.close()


def test_cancel_on_the_waiting_page_stops_the_document_and_offers_to_convert_it(site, browser):
    job_id = upload(site, browser)
    context, page = open_page(browser, site)
    page.goto(f"{site.base}/jobs/{job_id}")
    page.get_by_role("button", name="Cancel").click()
    page.get_by_role("button", name="Convert it").wait_for(timeout=15000)
    assert "Canceled" in page.locator("#job-status").inner_text()
    context.close()


def test_the_word_and_epub_buttons_download_in_one_click(site, browser, jobs):
    """Plain links: they work without JavaScript, and the page does not move or ask first."""
    from readablestem.pipeline import export_docx

    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    sign_in(page, site.base, ALICE)
    page.goto(f"{site.base}/jobs/{jobs['ready']}")
    ready = page.locator("#job-body")
    ready.locator("summary", has_text="Other formats").click()
    expected = [("EPUB", ".epub")]
    if export_docx.available():
        expected.insert(0, ("Word (.docx)", ".docx"))
    else:
        assert ready.get_by_role("link", name="Word (.docx)").count() == 0
    for name, ending in expected:
        link = ready.get_by_role("link", name=name)
        assert link.get_attribute("href") == f"/jobs/{jobs['ready']}/download{ending}"
        with page.expect_download() as download:
            link.click()
        assert download.value.suggested_filename.endswith(f"-{jobs['ready'][:6]}{ending}")
    context.close()


def test_a_link_into_a_closed_section_opens_it(site, browser, jobs):
    context, page = open_page(browser, site)
    page.goto(f"{site.base}/jobs/{jobs['ready']}")
    page.get_by_role("link", name="Confirm the language").click()
    expect(page.get_by_role("heading", name="Language", exact=True)).to_be_in_viewport()
    context.close()


def clean(page, axe_source: str, what: str) -> None:
    violations = strict_axe(page, axe_source)
    assert not violations, f"{what}: {describe(violations)}"


@pytest.mark.parametrize("viewport", [WIDE, PHONE], ids=["1280", "375"])
def test_the_job_page_passes_axe_also_with_the_language_control_open(
    site, browser, jobs, axe_source, viewport
):
    context, page = open_page(browser, site, viewport=viewport)
    page.goto(f"{site.base}/jobs/{jobs['decisions']}")
    clean(page, axe_source, "job page")
    shoot(page, "job-page", viewport)
    page.locator("summary", has_text="Title, language and contact line").click()
    page.locator("details.inline-details > summary").click()
    expect(page.get_by_label("Language of this document")).to_be_visible()
    clean(page, axe_source, "job page, language open")
    page.locator("summary", has_text="Conversion details").click()
    expect(page.get_by_text("Not run on this file:")).to_be_visible()
    clean(page, axe_source, "job page, checks disclosure open")
    shoot(page, "job-page-open", viewport)
    assert not sideways_overflow(page)
    context.close()

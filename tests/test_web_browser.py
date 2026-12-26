"""The app in a real browser (Playwright Chromium): CSP, htmx, and no-JS use; and the
axe-core download, helpers and browser fixture the other browser files import.

Run with: uv run pytest -m browser tests/test_web_browser.py
Needs `uv run playwright install chromium`. axe-core is downloaded once from the npm
registry (integrity-checked) into .cache/axe-core/; the tests skip if it cannot be.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import tarfile
from pathlib import Path

import pytest

from fixtures.web.live import free_port as free_port  # re-exported: the other files import it here
from fixtures.web.live import live_site
from fixtures.web.live import sign_in as sign_in  # re-exported, as above
from fixtures.web.support import ALICE, WebEnv, make_pdf
from readablestem.web import offices

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

AXE_VERSION = "4.14.0"
AXE_TARBALL = f"https://registry.npmjs.org/axe-core/-/axe-core-{AXE_VERSION}.tgz"
AXE_INTEGRITY = (
    "sha512-9WTZxEjsZ7b13TH8JPmbV2z8CHbl80/2hm3XPEG4JgNdQLK81IBRXmSxHfMA"
    "OkSqQeRxT/0dwNDz2GOm3zzpcQ=="
)
AXE_CACHE = (
    Path(__file__).resolve().parents[1] / ".cache" / "axe-core" / f"axe-{AXE_VERSION}.min.js"
)
BLOCKING_IMPACTS = {"serious", "critical"}
# The stricter scans of the other files: these rules, from moderate up.
WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]
STRICT_IMPACTS = {"moderate", "serious", "critical"}


@pytest.fixture(scope="module")
def axe_source() -> str:
    if AXE_CACHE.is_file():
        return AXE_CACHE.read_text(encoding="utf-8")
    import httpx

    try:
        tarball = httpx.get(AXE_TARBALL, timeout=30, follow_redirects=True).content
    except httpx.HTTPError as exc:
        pytest.skip(f"axe-core download failed: {type(exc).__name__}")
    digest = "sha512-" + base64.b64encode(hashlib.sha512(tarball).digest()).decode()
    assert digest == AXE_INTEGRITY, "axe-core tarball does not match its npm integrity"
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
        member = archive.extractfile("package/axe.min.js")
        assert member is not None
        source = member.read().decode("utf-8")
    # Write beside the target, then rename: with pytest-xdist several workers reach this at
    # once, and a plain write lets another worker read a half-written script.
    AXE_CACHE.parent.mkdir(parents=True, exist_ok=True)
    partial = AXE_CACHE.with_name(f"{AXE_CACHE.name}.{os.getpid()}.part")
    partial.write_text(source, encoding="utf-8")
    os.replace(partial, AXE_CACHE)
    return source


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """The app served by uvicorn on a free port (same process, so WP3/WP4 stubs that a
    review action calls can be monkeypatched)."""
    from readablestem.pipeline import assemble

    patch = pytest.MonkeyPatch()
    patch.setattr(assemble, "render_html", lambda **kw: "<html><body>re-rendered</body></html>")
    env = WebEnv(tmp_path_factory.mktemp("browser"))
    with live_site(env):
        yield env
    patch.undo()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch()
        except Exception as exc:  # pragma: no cover - browsers not installed
            pytest.skip(f"Chromium unavailable ({type(exc).__name__}); run playwright install")
        yield chromium
        chromium.close()


def upload_pdf(page, base: str, pages: int = 1) -> str:
    page.goto(f"{base}/app")
    page.locator("#pdf").set_input_files(
        files=[{"name": "notes.pdf", "mimeType": "application/pdf", "buffer": make_pdf(pages)}]
    )
    page.get_by_role("button", name="Upload and convert").click()
    page.wait_for_url(f"{base}/jobs/*")
    return page.url.rsplit("/", 1)[-1]


@pytest.fixture(scope="module")
def finished_job(site, browser) -> str:
    context = browser.new_context()
    page = context.new_page()
    sign_in(page, site.base, ALICE)
    job_id = upload_pdf(page, site.base)
    assert site.run_worker() == job_id
    context.close()
    return job_id


def axe_violations(page, axe_source: str) -> list[dict]:
    page.emulate_media(reduced_motion="reduce")  # ends a colour fade, which axe would measure
    page.add_script_tag(content=axe_source)
    results = page.evaluate("async () => await axe.run(document, {resultTypes: ['violations']})")
    return [v for v in results["violations"] if v["impact"] in BLOCKING_IMPACTS]


def no_js_violations(browser, site, path: str, axe_source: str) -> list[dict]:
    """axe on a page as a browser without JavaScript sees it.

    With scripting off, <noscript> content is live markup, but axe cannot run there (its
    timers never fire). So the page is loaded with JavaScript off, its DOM is taken with
    the <noscript> wrappers removed and the scripts dropped, and axe checks that copy in a
    normal page on the same origin (so the stylesheet still applies)."""
    nojs = browser.new_context(java_script_enabled=False)
    page = nojs.new_page()
    sign_in(page, site.base, ALICE)
    response = page.goto(site.base + path)
    assert response is not None and response.status == 200
    page.evaluate("document.querySelectorAll('script').forEach(s => s.remove())")
    html = page.content()
    nojs.close()
    html = html.replace("<noscript>", "").replace("</noscript>", "")
    context = browser.new_context(bypass_csp=True, java_script_enabled=True)
    page = context.new_page()
    page.goto(site.base + "/privacy")
    page.set_content(html)
    violations = axe_violations(page, axe_source)
    context.close()
    return violations


def describe(violations: list[dict]) -> str:
    return "\n".join(
        f"{v['id']} ({v['impact']}): {v['help']} -> {[n['target'] for n in v['nodes']][:3]}"
        for v in violations
    )


def test_pages_load_htmx_under_the_csp_without_violations(site, browser, finished_job):
    context = browser.new_context()
    context.add_init_script(
        "document.addEventListener('securitypolicyviolation', e => "
        "(window.__csp = window.__csp || []).push(e.violatedDirective + ' ' + e.blockedURI))"
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    sign_in(page, site.base, ALICE)
    for path in ("/", "/app", f"/jobs/{finished_job}", f"/jobs/{finished_job}/review"):
        page.goto(site.base + path)
        assert page.evaluate("typeof window.htmx") == "object", path
        assert page.evaluate("window.__csp || []") == [], path
    context.close()
    assert not [e for e in errors if "Content Security Policy" in e], errors


def test_review_page_renders_mathml(site, browser, finished_job):
    context = browser.new_context()
    page = context.new_page()
    sign_in(page, site.base, ALICE)
    page.goto(f"{site.base}/jobs/{finished_job}/review/list")
    # Equation 2 is not the first of its section in the review's order, so its card is folded.
    page.evaluate("document.querySelectorAll('details.compact-item').forEach(d => (d.open = true))")
    box = page.locator("#fix-p1-e3 .mathml-preview math").bounding_box()
    assert box is not None and box["width"] > 0
    page.goto(f"{site.base}/jobs/{finished_job}/review?item=p1-e3")  # equation 2's card
    box = page.locator("#decision .cmp-math math").bounding_box()
    assert box is not None and box["width"] > 0
    context.close()


def test_status_updates_live_with_htmx_then_shows_results(site, browser):
    context = browser.new_context()
    page = context.new_page()
    sign_in(page, site.base, ALICE)
    job_id = upload_pdf(page, site.base)
    assert "Waiting" in page.locator("#job-status").inner_text()
    page.evaluate("window.samePage = true")
    assert site.run_worker() == job_id
    # htmx polls every 3 s; once finished, the finished page is swapped in under the reader
    # (one poll contract, web/poll.py): the results and the link to the review, with no reload.
    page.wait_for_selector("#results-heading", timeout=15000)
    assert page.evaluate("window.samePage") is True  # swapped in, not reloaded
    assert page.get_by_role("link", name=re.compile(r"^Review 3 decisions$")).is_visible()
    # The tab title follows the finished state (the state table's label), then the document.
    title = page.title()
    assert title.endswith(": SECRET-HEADING Kinematics | ReadableSTEM")
    assert not title.startswith(("Waiting", "Converting", "Restarting"))
    context.close()


def test_everything_works_without_javascript(site, browser):
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    sign_in(page, site.base, ALICE)
    job_id = upload_pdf(page, site.base)
    assert page.locator('meta[http-equiv="refresh"]').count() == 0  # no unrequested reloads
    page.get_by_role("link", name="Reload this page every 15 seconds").click()
    assert page.locator('meta[http-equiv="refresh"]').count() == 1  # the user opted in
    assert page.get_by_role("link", name="Stop reloading this page").is_visible()
    assert site.run_worker() == job_id
    page.reload()
    assert page.locator("#results-heading").is_visible()
    assert page.locator('meta[http-equiv="refresh"]').count() == 0
    page.get_by_role("link", name=re.compile(r"^Review \d+ decisions?$")).click()
    # The first card is the highest risk: equation 3, which has no reading.
    page.get_by_role("button", name="Keep as image (equation 3)").click()
    page.locator("#decision-notice", has_text="Kept as an image").wait_for()
    page.get_by_role("link", name="List view").click()
    page.locator("#fix-p1-e4").get_by_label(re.compile("^I understand")).check()
    page.locator("#fix-p1-e4").get_by_role("button", name="Keep without a description").click()
    assert "Kept without a description" in page.locator("#review-progress").inner_text()
    context.close()


def test_the_one_page_summary_prints_on_one_letter_and_one_a4_page(tmp_path, browser):
    import pymupdf

    env = WebEnv(
        tmp_path,
        model_provider="anthropic",
        feature_image_pages=True,
        contact_email="help@readablestem.com",
    )
    with env.running() as client:
        html = client.get(offices.SUMMARY_PATH).text
    page = browser.new_page()
    page.set_content(html)
    for paper in ("Letter", "A4"):
        pdf = page.pdf(format=paper, print_background=True)
        assert pymupdf.open(stream=pdf, filetype="pdf").page_count == 1, paper
    # The headings step down: title, section, text (computed in print).
    page.emulate_media(media="print")
    sizes = page.evaluate(
        """() => ['h1', 'h2', 'p'].map(
            t => parseFloat(getComputedStyle(document.querySelector('main ' + t)).fontSize))"""
    )
    page.close()
    assert sizes[0] >= 1.4 * sizes[1] and sizes[1] >= 1.35 * sizes[2], sizes


def test_a_link_to_a_folded_answer_opens_it(site, browser):
    page = browser.new_page()
    page.goto(site.base + "/")
    page.get_by_role("link", name="Who can use it").click()
    page.get_by_text("ReadableSTEM is a free beta").wait_for(state="visible", timeout=5000)
    page.close()

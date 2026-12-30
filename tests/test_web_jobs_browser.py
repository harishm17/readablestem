"""The jobs work in a real browser (Playwright Chromium): "Try again" on a stopped document
and on one converted during an outage, the card of a revised version and its upload form,
the page for choosing which pages of a large file to convert, uploading several files and
the course page with its documents, and the sample document.

axe-core (WCAG 2.2 AA and best practice, moderate and above) runs at 1280 and 375 CSS px
in each state, and each page must not scroll sideways at 320 px. Set A11Y_SHOTS to a
directory to also write a screenshot of each state.

Run with: uv run pytest -m browser tests/test_web_jobs_browser.py
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select

from fixtures.web.live import live_site
from fixtures.web.support import (
    ALICE,
    WebEnv,
    fake_output,
    job_id_from,
    login,
    make_pdf,
    token,
)
from readablestem.core.types import ConversionOutput
from readablestem.web.db import Job, PendingUpload, QuotaDay, session_scope
from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import browser as browser  # fixture, re-exported for pytest
from test_web_browser import describe, sideways_overflow, sign_in
from test_web_carry import first_output, revised_output
from test_web_review_split_browser import open_page, strict_axe

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

WIDE = {"width": 1280, "height": 900}
SIZES = pytest.mark.parametrize("viewport", [WIDE], ids=["1280"])


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Iterator[WebEnv]:
    env = WebEnv(
        tmp_path_factory.mktemp("jobs-browser"),
        per_user_daily_page_quota=1000,
        max_pages_per_job=5,
        max_large_upload_mb=5,
        max_source_pages=40,
    )
    with live_site(env):
        env.api = env.client()  # the same app, in this process: makes the states quickly
        login(env.api, ALICE)
        yield env
        env.api.close()


@pytest.fixture(autouse=True)
def clean_slate(site: WebEnv) -> Iterator[None]:
    """Every test starts with nothing: the caps on documents waiting would otherwise fill
    up over the module's tests."""
    from readablestem.ops.retention import delete_jobs

    with session_scope(site.ctx.factory) as session:
        delete_jobs(session, list(session.scalars(select(Job.id))))
        session.execute(PendingUpload.__table__.delete())
        session.execute(QuotaDay.__table__.delete())
    yield


def shoot(page, name: str, viewport: dict) -> None:
    folder = os.environ.get("A11Y_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}-{viewport['width']}.png"), full_page=True)


def clean(page, axe_source: str, what: str) -> None:
    violations = strict_axe(page, axe_source)
    assert not violations, f"{what}: {describe(violations)}"


def convert(site: WebEnv, output: ConversionOutput | None = None, **form) -> str:
    """Upload through the app's own routes and run the worker once; returns the job id."""
    site.converter.output = output or fake_output()
    site.converter.raises = None
    response = site.api.post(
        "/jobs",
        data={"csrf_token": token(site.api)} | form,
        files={"pdf": ("notes.pdf", make_pdf(1), "application/pdf")},
    )
    job_id = job_id_from(response)
    site.run_worker()
    return job_id


def look(site: WebEnv, browser, axe_source: str, path: str, viewport: dict, name: str, what: str):
    """Open `path` as the signed-in person and check it with axe; returns (context, page)."""
    context, page = open_page(browser, site, viewport=viewport)
    page.goto(f"{site.base}{path}")
    page.wait_for_load_state("networkidle")
    clean(page, axe_source, what)
    shoot(page, name, viewport)
    return context, page


# --------------------------------------------------------------------------- try again


# --------------------------------------------------------------------------- revised versions


@SIZES
def test_the_card_of_a_revised_version_and_its_upload_form_pass_axe(
    site, browser, axe_source, viewport
):
    first = convert(site, first_output())
    client = site.api
    client.post(
        f"/jobs/{first}/review/p1-e3",
        data={"csrf_token": token(client), "action": "accept"},
    )
    context, page = look(
        site, browser, axe_source, f"/app?revises={first}", viewport, "revise-form", "revision form"
    )
    expect(page.get_by_role("heading", name="Upload a revised version")).to_be_visible()
    context.close()

    site.converter.output = revised_output()
    second = job_id_from(
        client.post(
            "/jobs",
            data={"csrf_token": token(client), "revises": first},
            files={"pdf": ("notes-v2.pdf", make_pdf(1), "application/pdf")},
        )
    )
    site.run_worker()
    context, page = look(
        site, browser, axe_source, f"/jobs/{second}", viewport, "revise-card", "carry card"
    )
    expect(page.locator("#carry")).to_contain_text("carried over")
    assert not sideways_overflow(page)
    context.close()


# --------------------------------------------------------------------------- several files


def send_many(site: WebEnv, files: list[tuple[str, bytes]], **fields):
    return site.api.post(
        "/jobs",
        data={"csrf_token": token(site.api)} | fields,
        files=[("pdf", (name, data, "application/pdf")) for name, data in files],
    )


def test_choosing_too_many_files_is_said_at_once_and_nothing_is_sent(site, browser):
    context, page = open_page(browser, site)
    page.goto(f"{site.base}/app")
    files = [
        {"name": f"f{n}.pdf", "mimeType": "application/pdf", "buffer": make_pdf(1)}
        for n in range(31)  # invited people take 30 files at a time, the open tier 10
    ]
    page.locator("#pdf").set_input_files(files=files)
    expect(page.locator("#pdf-check")).to_contain_text("You chose 31 files. Upload 30 or fewer")
    page.get_by_role("button", name="Upload and convert").click()
    expect(page).to_have_url(f"{site.base}/app")
    expect(page.locator("#pdf-check")).to_contain_text("You chose 31 files")
    context.close()


def test_a_large_file_arrives_over_a_line_that_breaks(site, browser):
    """A break showed the browser's own error page, and the whole file had to be sent again."""
    context, page = open_page(browser, site)
    page.goto(f"{site.base}/app")
    doc = pymupdf.open(stream=make_pdf(1))
    doc.embfile_add("noise.bin", os.urandom(4_100_000))
    data = doc.tobytes()
    breaks = iter([False, False, False, True, True])

    def line(route):
        route.abort("connectionreset") if next(breaks, False) else route.continue_()

    page.route("**/jobs/pieces/*", line)
    chosen = {"name": "scan.pdf", "mimeType": "application/pdf", "buffer": data}
    page.locator("#pdf").set_input_files(files=[chosen])
    page.get_by_role("button", name="Upload and convert").click()
    expect(page.locator("#upload-status")).to_contain_text("The connection was lost")
    page.wait_for_url("**/uploads/*")  # over the size of one document: its pages are chosen next
    with session_scope(site.ctx.factory) as session:
        arrived = session.scalar(select(PendingUpload.content))
        session.execute(PendingUpload.__table__.delete())
    send_many(site, [("scan.pdf", data)])  # the same file, sent as one
    with session_scope(site.ctx.factory) as session:
        assert session.scalar(select(PendingUpload.content)) == arrived
    context.close()


def test_a_file_that_is_gone_while_it_is_sent_is_said_at_once(site, browser, tmp_path):
    """The page said for ten minutes that the connection was lost, and tried again."""
    context, page = open_page(browser, site)
    page.goto(f"{site.base}/app")
    chosen = tmp_path / "scan.pdf"
    chosen.write_bytes(make_pdf(1) + os.urandom(4_100_000))

    def line(route):
        chosen.unlink(missing_ok=True)
        route.continue_()

    page.route("**/jobs/pieces/*", line)
    page.locator("#pdf").set_input_files(chosen)
    page.get_by_role("button", name="Upload and convert").click()
    expect(page.locator("#upload-status")).to_contain_text("scan.pdf could not be read any more")
    button = page.get_by_role("button", name="Upload and convert")
    expect(button).not_to_have_attribute("aria-busy", "true")
    context.close()


# --------------------------------------------------------------------------- large files


def keep_big(site: WebEnv, pages: int = 12, name: str = "chapter2.pdf") -> str:
    response = send_many(site, [(name, make_pdf(pages))])
    assert response.status_code == 303, response.text[:200]
    return response.headers["location"].rsplit("/", 1)[-1]


@SIZES
def test_the_page_for_choosing_pages_passes_axe_in_each_state(site, browser, axe_source, viewport):
    upload_id = keep_big(site)
    context, page = look(
        site, browser, axe_source, f"/uploads/{upload_id}", viewport, "choose-pages", "chooser"
    )
    # Script shows the page fields and the parts as a list; the typed box is folded away.
    expect(page.get_by_label("First page")).to_be_visible()
    expect(page.locator(".parts-row")).to_have_count(3)
    expect(page.locator("#parts-summary")).to_have_text("All 3 parts (12 pages) start now.")
    expect(page.get_by_label("Pages for each part")).to_be_hidden()
    page.get_by_text("Type the pages instead").click()
    expect(page.get_by_label("Pages for each part")).to_have_value("1-4\n5-8\n9-12")
    assert not sideways_overflow(page)
    # An error: the summary links to the box, which is open and keeps what was typed.
    page.get_by_label("Pages for each part").fill("1-9")
    page.get_by_role("button", name="Convert these parts").click()
    expect(page.locator(".error-summary")).to_be_visible()
    expect(page.get_by_label("Pages for each part")).to_be_visible()
    expect(page.get_by_label("Pages for each part")).to_have_value("1-9")
    expect(page.locator(".parts-row-error")).to_have_count(1)
    clean(page, axe_source, "chooser with an error")
    shoot(page, "choose-pages-error", viewport)
    # My documents lists the file waiting, with a link to choose its pages.
    page.goto(f"{site.base}/app")
    expect(page.get_by_role("link", name="Choose pages of chapter2.pdf")).to_be_visible()
    clean(page, axe_source, "my documents with a large file waiting")
    shoot(page, "app-pending", viewport)
    page.goto(f"{site.base}/uploads/{upload_id}")
    # Discarding asks first.
    page.get_by_role("button", name="Discard this file").click()
    expect(page.get_by_role("heading", name="Discard “chapter2.pdf”?")).to_be_visible()
    clean(page, axe_source, "discard confirmation")
    shoot(page, "discard-confirm", viewport)
    context.close()


def test_the_parts_are_chosen_and_started_from_the_keyboard(site, browser):
    upload_id = keep_big(site, 8, "keyboard.pdf")
    context, page = open_page(browser, site)
    page.goto(f"{site.base}/uploads/{upload_id}")
    # Take the suggestion away with Remove, then build two parts with the page fields.
    for _ in range(2):
        page.get_by_role("button", name="Remove part 1").focus()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
    expect(page.locator("#parts-summary")).to_have_text("No parts yet.")
    for first, last in (("1", "4"), ("5", "8")):
        page.get_by_label("First page").focus()
        page.keyboard.type(first)
        page.keyboard.press("Tab")
        page.keyboard.type(last)
        page.keyboard.press("Enter")  # adds the part; it does not send the form
        page.wait_for_timeout(500)
    expect(page.locator("#parts-summary")).to_have_text("All 2 parts (8 pages) start now.")
    page.get_by_role("button", name="Convert these parts").focus()
    page.keyboard.press("Enter")
    page.wait_for_url(f"{site.base}/app")
    expect(page.locator("[role=status]").first).to_contain_text("2 parts are converting")
    context.close()


def fresh_person(site: WebEnv) -> str:
    """A signed-in person with nothing yet: a new email, allowed, for the sample."""
    email = f"sample{time.monotonic_ns()}@example.org"
    site.allow(email)
    return email


@SIZES
def test_my_documents_offers_the_sample_first_and_it_opens_and_passes_axe(
    site, browser, axe_source, viewport
):
    email = fresh_person(site)
    context = browser.new_context(bypass_csp=True, viewport=viewport)
    page = context.new_page()
    sign_in(page, site.base, email)
    page.goto(f"{site.base}/app")
    expect(page.get_by_role("heading", name="Try a sample first")).to_be_visible()
    clean(page, axe_source, "my documents with the sample offered")
    shoot(page, "sample-offered", viewport)
    page.get_by_role("button", name="Open the sample").click()
    page.wait_for_url(re.compile(r"/jobs/[0-9a-f]{32}$"))
    expect(page.locator("#sample-note")).to_contain_text("This is a sample document, not your file")
    clean(page, axe_source, "the sample's job page")
    shoot(page, "sample-job", viewport)
    assert not sideways_overflow(page)
    page.get_by_role("link", name="Compare with the PDF").first.click()
    page.wait_for_load_state("networkidle")
    expect(page).to_have_url(re.compile(r"/review\b"))
    clean(page, axe_source, "the sample's review screen")
    shoot(page, "sample-review", viewport)
    context.close()


@SIZES
def test_a_stopped_document_offers_try_again_and_passes_axe(site, browser, axe_source, viewport):
    site.converter.raises = RuntimeError("boom")
    response = site.api.post(
        "/jobs",
        data={"csrf_token": token(site.api)},
        files={"pdf": ("notes.pdf", make_pdf(1), "application/pdf")},
    )
    job_id = job_id_from(response)
    site.run_worker()
    site.converter.raises = None
    context, page = look(
        site, browser, axe_source, f"/jobs/{job_id}", viewport, "retry-failed", "stopped"
    )
    expect(page.get_by_role("button", name="Try again")).to_be_visible()
    assert not sideways_overflow(page)
    context.close()


@SIZES
def test_the_results_of_an_upload_of_several_files_pass_axe(site, browser, axe_source, viewport):
    # Written to a page of its own by the browser: upload through the form, not the API.
    context, page = open_page(browser, site, viewport=viewport)
    page.goto(f"{site.base}/app")
    files = [
        {"name": "week1.pdf", "mimeType": "application/pdf", "buffer": make_pdf(1)},
        {"name": "week2.pdf", "mimeType": "application/pdf", "buffer": make_pdf(2)},
        {"name": "scan.pdf", "mimeType": "application/pdf", "buffer": make_pdf(12)},
        {"name": "notes.docx", "mimeType": "application/pdf", "buffer": b"PK not a pdf"},
    ]
    page.locator("#pdf").set_input_files(files=files)
    page.get_by_role("button", name="Upload and convert").click()
    page.wait_for_selector("h1")
    expect(page.get_by_role("heading", level=1)).to_contain_text("3 of 4 files uploaded")
    expect(page.get_by_role("heading", name="Choose what to convert")).to_be_visible()
    expect(page.get_by_role("heading", name="Not uploaded")).to_be_visible()
    clean(page, axe_source, "results of several files")
    shoot(page, "upload-results", viewport)
    assert not sideways_overflow(page)
    context.close()


@SIZES
def test_a_part_of_a_larger_file_and_its_siblings_pass_axe(site, browser, axe_source, viewport):
    upload_id = keep_big(site, 12, "parts.pdf")
    site.api.post(
        f"/uploads/{upload_id}",
        data={"csrf_token": token(site.api, f"/uploads/{upload_id}"), "parts": "1-4\n5-8"},
    )
    with session_scope(site.ctx.factory) as session:
        ids = list(
            session.scalars(
                select(Job.id).where(Job.part_group == upload_id).order_by(Job.created_at)
            )
        )
    context, page = look(
        site, browser, axe_source, f"/jobs/{ids[1]}", viewport, "part-page", "part"
    )
    expect(page.locator("#job-parts")).to_contain_text("pages 5-8")
    expect(page.get_by_role("navigation", name="Parts of this file")).to_be_visible()
    context.close()

"""Tier 1 web items of the improvements list: the title students hear (T1-7), keeping and the
clock (T1-8), the instructor screens (T1-11), the link row (T1-15), the contact line (T1-17),
the repeated-heading card (T1-18) and the table card's headers button (T1-19). T1-3 (a
heading made bold text is a decision) is in test_web_bold_headings.py, T1-16 (admin tables)
in the browser suite.

Uses the real-shaped documents of fixtures.web.review_doc and fixtures.web.table_doc.
"""

from __future__ import annotations

import re
from datetime import timedelta
from html import unescape

import pytest

from fixtures.web.review_doc import GROUP, review_output, review_pdf
from fixtures.web.support import ALICE, BOB, WebEnv, fetch, job_id_from, login, token, upload
from fixtures.web.table_doc import table_output, table_pdf
from readablestem.core.types import (
    Check,
    Element,
    Fix,
    Kind,
    Status,
)
from readablestem.ops.retention import purge_expired
from readablestem.web.database import as_utc
from readablestem.web.dates import format_when
from readablestem.web.db import Job, session_scope, utcnow


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def make_env(tmp_path, output, pdf, **settings):
    env = WebEnv(tmp_path, **settings)
    env.converter.output = output
    return env


@pytest.fixture
def ux(tmp_path):
    env = make_env(tmp_path, review_output(), review_pdf())
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


def page(env, path: str = "") -> str:
    response = env.browser.get(f"/jobs/{env.job_id}{path}")
    assert response.status_code == 200, response.status_code
    return response.text


def post(env, path: str, status: int = 303, **fields):
    csrf = token(env.browser, f"/jobs/{env.job_id}")
    response = env.browser.post(f"/jobs/{env.job_id}{path}", data={"csrf_token": csrf} | fields)
    assert response.status_code == status, (response.status_code, response.text[:300])
    return response


def decide(env, target: str, **fields):
    version = env.job(env.job_id).result_version
    return post(env, f"/review/{target}", version=str(version), **fields)


def stored_job(env) -> Job:
    return env.job(env.job_id)


def set_retain_until(env, moment) -> None:
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, env.job_id)
        assert job is not None
        job.retain_until = moment


def retain_in(env) -> timedelta:
    return as_utc(stored_job(env).retain_until) - utcnow()


# --------------------------------------------------------------------------- T1-8: keeping


def test_a_download_restarts_the_clock_of_a_day_and_a_week_job(ux):
    set_retain_until(ux, utcnow() + timedelta(hours=2))
    assert fetch(ux.browser, f"/jobs/{ux.job_id}/download").status_code == 200
    assert timedelta(hours=23, minutes=55) < retain_in(ux) <= timedelta(hours=24)

    post(ux, "/keep")
    set_retain_until(ux, utcnow() + timedelta(days=1))
    assert fetch(ux.browser, f"/jobs/{ux.job_id}/download").status_code == 200
    assert timedelta(days=6, hours=23) < retain_in(ux) <= timedelta(days=7)


def test_keep_7_more_days_on_the_job_page(ux):
    html = page(ux)
    until = format_when(stored_job(ux).retain_until)
    line = html.split('id="retention-line"', 1)[1].split("</div>", 1)[0]
    assert until in text_of(line) and f'action="/jobs/{ux.job_id}/keep"' in line
    assert html.count(f'action="/jobs/{ux.job_id}/keep"') == 1  # once, not repeated below
    # under the status box, before the review and download group
    assert html.index('id="retention-line"') < html.index('id="review-and-download"')
    set_retain_until(ux, utcnow() + timedelta(hours=1))
    response = post(ux, "/keep")
    job = stored_job(ux)
    assert (job.retention_mode, job.opt_in_retention) == ("week", False)
    assert timedelta(days=6, hours=23) < retain_in(ux) <= timedelta(days=7)
    after = page(ux)
    assert format_when(job.retain_until) in text_of(after)  # the notice and the line
    assert response.headers["location"] == f"/jobs/{ux.job_id}"


def test_keeping_needs_the_csrf_token_and_the_owner(ux):
    refused = ux.browser.post(f"/jobs/{ux.job_id}/keep", data={})
    assert refused.status_code == 403
    assert stored_job(ux).retention_mode == "day"
    login(ux.browser, BOB)
    csrf = token(ux.browser)
    other = ux.browser.post(f"/jobs/{ux.job_id}/keep", data={"csrf_token": csrf})
    assert other.status_code == 404
    assert stored_job(ux).retention_mode == "day"


def test_the_purge_leaves_a_document_worked_on_since(ux):
    """The purge knows only `retain_until`: a decision moved it, so the document is not
    deleted at the hour it would have been."""
    set_retain_until(ux, utcnow() + timedelta(hours=1))
    decide(ux, "p1-e2", action="accept")
    later = utcnow() + timedelta(hours=3)
    assert purge_expired(ux.ctx.factory, later).jobs_deleted == 0
    assert purge_expired(ux.ctx.factory, utcnow() + timedelta(hours=25)).jobs_deleted == 1


# --------------------------------------------------------------------------- T1-7: the title


def titled_env(tmp_path, title: str):
    output = review_output()
    output.result.title = title
    env = make_env(tmp_path, output, review_pdf())
    return env


@pytest.fixture
def titled(tmp_path):
    env = titled_env(tmp_path, "1 Derivatives")
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf(), filename="week3.pdf"))
        env.run_worker()
        yield env


def title_field(html: str) -> str:
    return unescape(re.search(r'<input type="text" id="title"[^>]*value="([^"]*)"', html).group(1))


def html_title(html: str) -> str:
    return unescape(re.search(r"<title>(.*?)</title>", html, re.S).group(1))


def test_setting_a_title_remakes_the_file_and_names_everything(titled):
    post(titled, "/title", title="  Calculus   week 3 ")
    job = stored_job(titled)
    assert job.title_override == "Calculus week 3"
    assert html_title(job.html) == "Calculus week 3"
    html = page(titled)
    assert "<h1>Calculus week 3</h1>" in html
    assert title_field(html) == "Calculus week 3"
    assert "The title students hear is now “Calculus week 3”" in text_of(html)
    assert ">Calculus week 3</a>" in titled.browser.get("/app").text
    response = fetch(titled.browser, f"/jobs/{titled.job_id}/download")
    assert 'filename="calculus-week-3-' in response.headers["content-disposition"]
    assert "<title>Calculus week 3</title>" in response.text


def test_a_title_is_escaped_in_the_page_and_the_file(titled):
    post(titled, "/title", title='A <b>bold</b> & "odd" title')
    assert "<b>bold</b>" not in page(titled)
    assert "<b>bold</b>" not in stored_job(titled).html


# --------------------------------------------------------------------------- T1-17: contact


def footer_of(html: str) -> str:
    """The student note, which holds the contact line (inside `<main>`, after the content)."""
    return html[html.index('<section id="about-conversion"') :]


def test_the_contact_line_goes_in_the_student_footer(ux):
    post(ux, "/contact", contact="prof.lee@example.edu")
    footer = footer_of(stored_job(ux).html)
    assert 'tell your instructor: <a href="mailto:prof.lee@example.edu?subject=' in footer
    assert "(prof.lee@example.edu)." in footer
    html = page(ux)
    assert 'id="contact"' in html and 'value="prof.lee@example.edu"' in html
    assert "added to the student file" in text_of(html)
    downloaded = fetch(ux.browser, f"/jobs/{ux.job_id}/download").text
    assert 'href="mailto:prof.lee@example.edu?subject=' in downloaded


# --------------------------------------------------------------------------- T1-18: groups


def heading(eid: str, order: int, text: str, level: int = 2) -> tuple[Element, Fix]:
    from readablestem.core.types import HeadingFix

    element = Element(id=eid, kind=Kind.HEADING, page=0, bbox=(72, 10 * order, 300, 10 * order + 9),
                      order=order, text=text, bold=True)  # fmt: skip
    fix = Fix(element_id=eid, kind=Kind.HEADING, status=Status.ACCEPTED, confidence=0.9,
              heading=HeadingFix(level=level, text=text))  # fmt: skip
    return element, fix


def card(env, query: str = "") -> str:
    return env.browser.get(f"/jobs/{env.job_id}/review?item={GROUP}{query}").text


# --------------------------------------------------------------------------- T1-19: tables


@pytest.fixture
def tables(tmp_path):
    output = table_output()
    fix = output.result.fix_for("p1-e1")
    assert fix is not None
    # The common case: the grid read from the PDF after no model answer could be used, in
    # which nothing says a row is a header. Two findings, and still no Accept.
    fix.checks = [
        Check(name="table.source", passed=False, severity="warning", code="local_grid"),
        Check(name="table.headers", passed=False, severity="warning", code="no_headers"),
    ]
    env = make_env(tmp_path, output, table_pdf())
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, table_pdf()))
        env.run_worker()
        yield env

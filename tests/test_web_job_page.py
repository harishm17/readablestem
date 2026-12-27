"""The job page: what it says about incomplete and failed jobs, the results summary
(counts, cost, the checks of the HTML file) and the queue position.

Outcomes that need the real pipeline (a spend cap that runs out part way, scanned pages
in a real PDF) are in test_web_outcomes.py; here the fake converter returns results
shaped like them, so each page state can be checked on its own.
"""

from __future__ import annotations

import base64
import re
from html import unescape

import pytest

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    fetch,
    job_id_from,
    login,
    make_pdf,
    token,
    upload,
)
from readablestem.core.types import Notice, Status
from readablestem.web import states
from readablestem.web.db import Job, session_scope
from readablestem.web.outcome import FAILURES


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        yield env


def page_text(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


def title(html: str) -> str:
    match = re.search(r"<title>(.*?)</title>", html, flags=re.S)
    assert match
    return unescape(" ".join(match.group(1).split()))


def status_box(html: str) -> str:
    start = html.index('id="job-status"')
    return html[start : html.index("</div>", start)]


def section(html: str, heading_id: str) -> str:
    start = html.index(f'id="{heading_id}"')
    return html[start : html.index("</section>", start)]


def convert(web, **update) -> str:
    """Upload a PDF and let the worker store the fake result, changed by `update`."""
    result = web.converter.output.result
    for name, value in update.items():
        setattr(result, name, value)
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    assert web.run_worker() == job_id
    return job_id


# --------------------------------------------------------------------------- outcomes


def stop_part_way(web) -> None:
    """The fake result as a daily-cap stop leaves it: the abstained equation was never
    converted because the budget ran out."""
    fix = web.converter.output.result.fix_for("p1-e5")
    assert fix is not None
    fix.status, fix.reason = Status.FAILED, "budget_daily"


def test_a_job_stopped_early_says_so_in_the_title_status_and_results(web):
    stop_part_way(web)
    job_id = convert(web, stopped_by="budget_daily")
    assert web.job(job_id).error_code == "budget_daily"
    html = web.browser.get(f"/jobs/{job_id}").text
    # What the budget stopped is converted first: it is not a decision for a person.
    label = states.TABLE["not_finished"].label
    assert title(html) == f"{label}: SECRET-HEADING Kinematics | ReadableSTEM"
    text = page_text(html)
    assert "1 of 4 equations and figures were not converted" in text
    assert "The accessible HTML is ready" not in text
    results = page_text(section(html, "results-heading"))
    assert "Stopped early: part of this document was not converted" in results
    assert 'id="partial-note"' in html


@pytest.mark.parametrize("code", ["page_reader_stopped", "reader_limit_reached"])
def test_a_page_a_cap_stopped_the_reader_before_is_named_as_left_to_the_rules(web, code):
    """Every item was converted, but the model did not read one page: the job says which, and
    never that nothing was left."""
    left = Notice(code=code, page=0, review="optional")
    job_id = convert(web, stopped_by="budget_daily", notices=[left])
    assert web.job(job_id).error_code == "budget_daily"
    text = page_text(web.browser.get(f"/jobs/{job_id}").text)
    assert "Page 1 was not read" in text
    assert "equations and figures were not converted" not in text


def test_a_finished_file_is_ready_to_post_once_opened_and_the_reader_notes_are_listed(web):
    """Nothing to decide is not a check: until somebody opens the file the page says nobody has,
    and what the page reader told the reviewer is listed there, the exam choice first."""
    result = web.converter.output.result
    result.elements = [e for e in result.elements if e.kind == "heading"]
    slip, exam = "Problem 14 <b>reads</b> oddly.", "This is a midterm but the exam option is off."
    job_id = convert(web, fixes=[], reader_notes={0: [slip, exam], 1: [slip]})
    html = web.browser.get(f"/jobs/{job_id}").text
    assert title(html).startswith(states.TABLE["not_checked"].label)
    assert "flagged nothing" not in page_text(html)
    notes = section(html, "worth-checking-heading")
    assert "&lt;b&gt;reads" in notes and "Pages" in notes and "page=2#page-view" in notes
    assert notes.index("exam option is off") < notes.index("Problem 14")
    assert web.browser.get(f"/jobs/{job_id}/view").status_code == 200
    html = web.browser.get(f"/jobs/{job_id}").text
    assert title(html).startswith(states.TABLE["ready"].label)


def test_a_pdf_with_no_content_says_so_in_the_status_box(web):
    job_id = convert(web, elements=[], fixes=[])
    assert web.job(job_id).error_code == "no_content"
    why = page_text(status_box(web.browser.get(f"/jobs/{job_id}").text))
    assert FAILURES["no_content"].words in why


# --------------------------------------------------------------------------- results


def test_the_job_page_shows_no_model_cost(web):
    """T1-11, then WS10.9: the model's cost is for the admin page. The owner is told one thing
    about money, once the job is done, on the document's Record page (not the document page):
    what the document has cost in all (`$0.50` here)."""
    job_id = convert(web)
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.cost_usd = 0.5  # an earlier attempt was interrupted after spending
    html = web.browser.get(f"/jobs/{job_id}").text
    assert "Model cost" not in html and "$0.012" not in html and "$0.50" not in html
    record = web.browser.get(f"/jobs/{job_id}/record").text
    assert record.count("$0.50") == 1 and 'id="settled-cost"' in record


@pytest.fixture
def titled(tmp_path):
    output = review_output()
    output.result.title = "1 Derivatives"
    env = WebEnv(tmp_path)
    env.converter.output = output
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf(), filename="week3.pdf"))
        env.run_worker()
        yield env


def change(env, path: str, **fields):
    csrf = token(env.browser, f"/jobs/{env.job_id}")
    response = env.browser.post(f"/jobs/{env.job_id}{path}", data={"csrf_token": csrf} | fields)
    assert response.status_code == 303, (response.status_code, response.text[:300])
    return response


def own_page(env) -> str:
    response = env.browser.get(f"/jobs/{env.job_id}")
    assert response.status_code == 200, response.status_code
    return response.text


def title_field(html: str) -> str:
    return unescape(re.search(r'<input type="text" id="title"[^>]*value="([^"]*)"', html).group(1))


def test_setting_a_title_remakes_the_file_and_names_everything(titled):
    response = change(titled, "/title", title="  Calculus   week 3 ")
    job = titled.job(titled.job_id)
    assert job.title_override == "Calculus week 3"
    assert title(job.html) == "Calculus week 3"
    html = own_page(titled)
    assert "<h1>Calculus week 3</h1>" in html
    assert title_field(html) == "Calculus week 3"
    # the notice lives in the session cookie, which carries no content (`deps.flash`)
    cookie = response.headers["set-cookie"].split("=", 1)[1].split(".", 1)[0]
    assert "Calculus" not in base64.b64decode(cookie + "=" * (-len(cookie) % 4)).decode()
    assert ">Calculus week 3</a>" in titled.browser.get("/app").text
    response = fetch(titled.browser, f"/jobs/{titled.job_id}/download")
    # The file keeps the uploaded file's name, so it sits beside the original (finding 17).
    assert 'filename="week3-' in response.headers["content-disposition"]
    assert "<title>Calculus week 3</title>" in response.text


def test_a_title_is_escaped_in_the_page_and_the_file(titled):
    change(titled, "/title", title='A <b>bold</b> & "odd" title')
    assert "<b>bold</b>" not in own_page(titled)
    assert "<b>bold</b>" not in titled.job(titled.job_id).html


def test_the_contact_line_goes_in_the_student_footer(titled):
    change(titled, "/contact", contact="prof.lee@example.edu")
    html = titled.job(titled.job_id).html
    footer = html[html.index('<section id="about-conversion"') :]
    assert 'tell your instructor: <a href="mailto:prof.lee@example.edu?subject=' in footer
    assert "(prof.lee@example.edu)." in footer
    page = own_page(titled)
    assert 'id="contact"' in page and 'value="prof.lee@example.edu"' in page
    assert "added to the student file" in page_text(page)
    downloaded = fetch(titled.browser, f"/jobs/{titled.job_id}/download").text
    assert 'href="mailto:prof.lee@example.edu?subject=' in downloaded


def test_a_person_can_say_they_read_it_until_something_changes(titled):
    """Once no decision is open: the student page then names it, with the day, and no longer
    says that nobody reviewed it. Taken back by the person, or by any later change to what
    they read; never said from a page drawn before one."""
    said, unsaid = "Your instructor read this version against the PDF on", "not been reviewed by"
    change(titled, "/read-through", read="yes")
    assert said not in titled.job(titled.job_id).html, "a decision is still open"
    note = titled.converter.output.result.fix_for("p1-e5")  # an optional one
    titled.job_id = convert(titled, fixes=[note])
    change(titled, "/read-through", read="yes")
    html = titled.job(titled.job_id).html
    assert said in html and unsaid not in html
    change(titled, "/review/p1-e5", action="accept")  # "Looks right": students get the same
    assert said in titled.browser.get(f"/jobs/{titled.job_id}/view").text
    assert "Read against the PDF on" in page_text(own_page(titled))
    assert (
        "read the whole version against" in titled.browser.get(f"/jobs/{titled.job_id}/record").text
    )
    change(titled, "/read-through", read="no")
    assert unsaid in titled.job(titled.job_id).html
    before = titled.job(titled.job_id).result_version
    change(titled, "/read-through", read="yes")
    change(titled, "/language", lang="fr")
    assert said not in titled.job(titled.job_id).html
    assert "no longer says you read it" in page_text(own_page(titled))
    change(titled, "/read-through", read="yes", version=str(before))
    assert said not in titled.job(titled.job_id).html


def test_the_preview_of_one_page_holds_only_that_page(titled):
    """The review screen's comparison: nothing of the other pages to tab through or hear."""
    change(titled, "/title", title="Vectors")  # the file made for real, not the stand-in
    whole = titled.job(titled.job_id).html
    pages = {n: set(re.findall(rf'id="(p{n}-e\d+)"', whole)) for n in (1, 2)}
    assert pages[1] and pages[2]
    start = titled.browser.get(f"/jobs/{titled.job_id}/preview").text
    assert pages[1] <= set(re.findall(r'id="([^"]+)"', start))  # the job page's picture of it
    for number, other in ((1, 2), (2, 1)):
        shown = titled.browser.get(f"/jobs/{titled.job_id}/preview?page={number}").text
        assert pages[number] <= set(re.findall(r'id="([^"]+)"', shown))
        assert not re.search(rf'id="p{other}-e', shown) and "skip-link readable" not in shown
    # A part of a longer file: its first page is page 41 of the whole one, and marked so.
    titled.job_id = convert(titled, source_pages=[40, 41, 42])
    change(titled, "/title", title="Vectors, part 2")
    shown = titled.browser.get(f"/jobs/{titled.job_id}/preview?page=2").text
    assert 'id="pagebreak-42"' in shown and pages[2] <= set(re.findall(r'id="([^"]+)"', shown))

"""The job page in each state, and its routes: progress, the draft question, the language.

The fake converter's result is changed per test (as in test_web_job_page.py): it has a
heading, a paragraph, two accepted or waiting equations, an abstained equation and a
figure waiting for a decision, so 3 decisions are open until a test makes them.
"""

from __future__ import annotations

import logging
import re
from html import unescape

import pytest

from fixtures.web.support import ALICE, BOB, WebEnv, job_id_from, login, make_pdf, token, upload
from readablestem.core.types import (
    DocumentResult,
    Element,
    EquationFix,
    Fix,
    Kind,
    Notice,
    Status,
)
from readablestem.web import output, states
from readablestem.web.db import Job, JobStatus, session_scope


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


def section(html: str, heading_id: str) -> str:
    start = html.index(f'id="{heading_id}"')
    return html[start : html.index("</section>", start)]


def convert(web, **update) -> str:
    result = web.converter.output.result
    for name, value in update.items():
        setattr(result, name, value)
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    assert web.run_worker() == job_id
    return job_id


def decide_everything(web, *, keep_as_image: tuple[str, ...] = ()) -> None:
    """Make every open decision of the fake result before it is converted: accept the
    proposals, fill in nothing (an abstained equation is kept as an image)."""
    for fix in web.converter.output.result.fixes:
        if fix.pending:
            if fix.element_id in keep_as_image or fix.status is Status.ABSTAINED:
                fix.status = Status.REJECTED
            else:
                fix.status = Status.ACCEPTED
            fix.reviewed = True


def stored(web, job_id: str) -> DocumentResult:
    return DocumentResult.model_validate(web.job(job_id).result_json)


# --------------------------------------------------------------------------- headlines


def test_open_decisions_are_the_headline_and_the_review_is_one_click_away(web):
    job_id = convert(web)
    html = web.browser.get(f"/jobs/{job_id}").text
    # The state is said once: decisions open is never "Converted" or "Ready" (F-033).
    label = states.TABLE["needs_decisions"].label
    assert title(html) == f"{label}: SECRET-HEADING Kinematics | ReadableSTEM"
    status = page_text(section_of_status(html))
    assert label in status and "Converted" not in status
    assert "3 questions need an answer before you give it to students." in status
    # The review is the status box's next step, one click from the top of the page.
    status_box = html[html.index('id="job-status"') : html.index('id="student-page-heading"')]
    assert re.search(
        rf'<a [^>]*href="/jobs/{job_id}/review\?item=p1-e5"><span>Answer 3 questions', status_box
    )
    assert f'href="/jobs/{job_id}/draft"' in html
    assert f'href="/jobs/{job_id}/download"' not in html  # downloading asks first
    assert 'id="ready-heading"' not in html


def test_a_text_decision_is_one_decision_and_deciding_it_makes_the_job_shareable(web):
    decide_everything(web)
    result = web.converter.output.result
    result.fixes = [f for f in result.fixes if f.element_id != "p1-e5"]
    result.elements = [e for e in result.elements if e.id != "p1-e5"]
    for fix in result.fixes:
        fix.reviewed = False
    paragraph = next(e for e in result.elements if e.kind is Kind.PARAGRAPH)
    paragraph.text, paragraph.lang, paragraph.reasons = "שלום עולם", "he", ["rtl_text"]
    result.fixes.append(
        Fix(
            element_id=paragraph.id,
            kind=Kind.PARAGRAPH,
            status=Status.NEEDS_REVIEW,
            review="required",
            reason="text.rtl_order",
        )
    )
    job_id = convert(web)
    html = web.browser.get(f"/jobs/{job_id}").text
    assert title(html).startswith(f"{states.TABLE['needs_decisions'].label}:")
    review = web.browser.get(f"/jobs/{job_id}/review").text
    assert "שלום עולם" in review and 'lang="he"' in review and 'dir="auto"' in review
    form = {"csrf_token": token(web.browser, f"/jobs/{job_id}/review"), "action": "accept"}
    response = web.browser.post(f"/jobs/{job_id}/review/{paragraph.id}", data=form)
    assert response.status_code == 303
    html = web.browser.get(f"/jobs/{job_id}").text
    assert title(html).startswith("Converted:")


def section_of_main(html: str) -> str:
    return html[html.index("<main") : html.index("</main>")]


def section_of_status(html: str) -> str:
    start = html.index('id="job-status"')
    return html[start : html.index("</div>", start)]


def test_an_ai_outage_is_not_shown_as_finished(web):
    result = web.converter.output.result
    for fix in result.fixes:
        if fix.kind in (Kind.EQUATION, Kind.FIGURE):
            fix.status, fix.reason, fix.equation, fix.figure = (
                Status.FAILED,
                "model_timeout",
                None,
                None,
            )
    job_id = convert(web)
    html = web.browser.get(f"/jobs/{job_id}").text
    # The way on is to have it converted, before anybody decides about what was not.
    label = states.TABLE["not_finished"].label
    assert title(html) == f"{label}: SECRET-HEADING Kinematics | ReadableSTEM"
    text = page_text(html)
    assert "4 of 4 equations and figures were not converted" in text
    assert "Nothing is wrong with your PDF" in text
    assert "4 questions need an answer before you give it to students." in text
    assert 'id="partial-note"' in html
    assert "All 0 checks" not in text
    # The waiting page gets the same note when its poll finds the job finished.
    polled = web.browser.get(f"/jobs/{job_id}/status?v=x", headers={"HX-Request": "true"})
    assert polled.status_code == 200 and 'id="partial-note"' in polled.text


def stop(web, job_id: str, code: str, retries: int = 0) -> None:
    """The job as a stopped conversion leaves it: its earlier result still stored, and the
    worker's progress stopped part way through the figures."""
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.status, job.error_code, job.retries = JobStatus.FAILED, code, retries
        job.progress_json = {"stages": {"layout": {"done": 1, "total": 1}, "figures": {}}}


def test_a_stopped_job_offers_no_decisions_and_nothing_to_keep(web):
    """F-314, F-316: a stopped job's stored result had 3 decisions open; the page does not say
    they need you (there is no review to open) and does not offer to keep the document."""
    job_id = convert(web)
    stop(web, job_id, "timeout")
    html = web.browser.get(f"/jobs/{job_id}").text
    status = page_text(section_of_status(html))
    assert states.TABLE["stopped_service"].label in status
    assert "questions need an answer" not in page_text(html)
    assert f'action="/jobs/{job_id}/keep"' not in html
    assert f'action="/jobs/{job_id}/retry"' in html


@pytest.mark.parametrize("part", ["element", "page_route", "changed_since", "decisions_open"])
def test_a_result_a_newer_version_stored_keeps_its_page_and_its_file(web, part):
    """After a rollback a stored result can hold a kind this version does not know: the document
    says so and its file is served as it was; its review says the same, never a fault page. A
    file that a later change is not in, or that is a draft, is not handed out."""
    if part != "decisions_open":
        clean(web.converter.output.result)
    job_id = convert(web)
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        data = dict(job.result_json)
        if part != "page_route":
            data["elements"] = [{**data["elements"][0], "kind": "hologram"}, *data["elements"][1:]]
        else:
            data["page_routes"] = [{"page": 0, "route": "r9", "reason": "new"}]
        data["pipeline_version"] = "999.0.0"
        job.error_code = "budget_daily"
        job.result_json = data
        if part == "decisions_open":  # a shape only the version that counted them can read
            job.result_json = {
                **data,
                "stopped_by": "budget_daily",
                "fixes": [{**fix, "reason": {"code": "new"}} for fix in data["fixes"]],
            }
            job.open_decisions = 3
        if part == "changed_since":
            output.output_changed(job, output.DECISION)
    has_file = part in ("element", "page_route")
    said = states.TABLE["newer_version"].label
    client = web.browser
    page = client.get(f"/jobs/{job_id}")
    assert page.status_code == 200 and said in title(page.text)
    assert ("Download the HTML file" in section_of_status(page.text)) is has_file
    file = client.get(f"/jobs/{job_id}/download", follow_redirects=True)
    assert file.status_code == (200 if has_file else 409)
    listed = client.get("/app")
    assert listed.status_code == 200 and said in page_text(listed.text)
    assert f'action="/jobs/{job_id}/retry"' not in listed.text
    review = client.get(f"/jobs/{job_id}/review", follow_redirects=True)
    assert review.status_code == 409 and said in page_text(review.text)
    assert "<form" not in section_of_main(review.text)


def test_a_job_with_no_tries_left_is_never_told_to_try_again(web):
    """F-315: with the three tries used, nothing on the page offers "Try again"."""
    job_id = convert(web)
    stop(web, job_id, "timeout", retries=states.MAX_RETRIES_PER_JOB)
    html = web.browser.get(f"/jobs/{job_id}").text
    assert states.TABLE["stopped_no_tries"].label in page_text(section_of_status(html))
    assert "Try again" not in page_text(html)
    assert f'action="/jobs/{job_id}/retry"' not in html


def test_the_steps_say_what_goes_on_between_the_last_page_and_the_html_file(web):
    """In a long document each of these took up to a minute, and the page said the layout was
    still being read, or had a tick at every step."""
    job_id = convert(web)
    layout, read = {"done": 1, "total": 2}, {"done": 2, "total": 2}

    def steps(**stages) -> str:
        with session_scope(web.ctx.factory) as session:
            job = session.get(Job, job_id)
            assert job is not None
            job.status, job.progress_json = JobStatus.RUNNING, {"stages": stages}
        polled = web.browser.get(f"/jobs/{job_id}/progress", headers={"HX-Request": "true"})
        return page_text(polled.text)

    now = "(in progress)"
    assert f"1 of 2 pages {now}" in steps(layout=layout)
    assert f"1 of 2 pages {now}" in steps(layout=read, pages={"done": 1, "total": 2})
    joining = steps(layout=layout, pages=read)
    assert f"Putting the pages together {now}" in joining and joining.count(now) == 1
    asking = steps(layout=read, pages=read, tables={"done": 0, "total": 2})
    assert "Tables: 0 of 2" in asking and "Building the HTML file" not in asking
    building = steps(layout=read, pages=read, tables=read)
    assert f"Building the HTML file {now}" in building and building.count(now) == 1


# --------------------------------------------------------------------------- what was checked

# A page stored before the statement existed: no render meta, so the app makes it again from
# the result (`routes.files.current_file`) and every surface reads the same result.
OLD_PAGE = "<!doctype html><html lang='en'><head><title>T</title></head><body></body></html>"


def clean(result: DocumentResult) -> None:
    """The fake result with every item converted and nothing flagged (a clean typed page)."""
    result.elements = [e for e in result.elements if e.id != "p1-e5"]
    result.fixes = [f for f in result.fixes if f.element_id != "p1-e5"]
    for fix in result.fixes:
        fix.status, fix.reviewed, fix.checks = Status.ACCEPTED, False, []
    result.html = OLD_PAGE


def equations(result: DocumentResult, n: int, **fix) -> None:
    """`n` block equations in place of the fake result's parts; with `fix`, each has a
    converted proposal with those fields."""
    result.elements = [result.elements[0]] + [
        Element(id=f"p1-q{i}", kind=Kind.EQUATION, page=0, bbox=(0, i, 1, i + 1),
                order=i + 1, display="block")
        for i in range(n)
    ]  # fmt: skip
    result.fixes = [result.fixes[0]]
    if fix:
        result.fixes += [
            Fix(element_id=f"p1-q{i}", kind=Kind.EQUATION,
                equation=EquationFix(latex="x", mathml="<math><mi>x</mi></math>",
                                     speech="x", display="block"), **fix)
            for i in range(n)
        ]  # fmt: skip
    result.html = OLD_PAGE


# --------------------------------------------------------------------------- draft


def test_a_draft_download_asks_first_and_says_what_students_get(web):
    job_id = convert(web)
    page = web.browser.get(f"/jobs/{job_id}/draft")
    assert page.status_code == 200
    text = page_text(page.text)
    assert "3 decisions are still open." in text
    # (the abstained equation is the picture)
    assert "For 1 equation and 1 figure" in text
    assert "1 equation is a picture" in text
    assert (
        f'<a class="button" href="/jobs/{job_id}/review?item=p1-e5">Answer 3 questions first'
        in (page.text)
    )


# --------------------------------------------------------------------------- language


def post_language(web, job_id: str, lang: str, client=None):
    client = client or web.browser
    return client.post(f"/jobs/{job_id}/language", data={"csrf_token": token(client), "lang": lang})


def test_the_language_can_be_confirmed_or_changed(web, caplog):
    caplog.set_level(logging.INFO)
    # Detected from the text, it is stated and can be changed; one the text did not settle is asked.
    sure = convert(web, lang_source="detected", notices=[Notice(code="lang_detected")])
    html = web.browser.get(f"/jobs/{sure}").text
    assert "Language: English (detected; your PDF did not say)." in page_text(html)
    assert "Confirm this language" not in html and 'id="worth-checking-heading"' not in html
    job_id = convert(web, lang_source="default", notices=[Notice(code="lang_assumed")])
    html = web.browser.get(f"/jobs/{job_id}").text
    language = section(html, "language-heading")
    assert '<label for="document-language">Language of this document</label>' in language
    assert "Confirm this language" in language
    before = web.job(job_id).result_version
    response = post_language(web, job_id, "fr")
    assert response.status_code == 303
    # No fragment: the confirmation at the top takes focus (a fragment kept it off).
    assert response.headers["location"] == f"/jobs/{job_id}?checks=0"
    after = stored(web, job_id)
    assert (after.lang, after.lang_source, after.notices) == ("fr", "user", [])
    job = web.job(job_id)
    assert '<html lang="fr">' in web.browser.get(f"/jobs/{job_id}/view").text
    assert job.result_version == before + 1
    page = web.browser.get(f"/jobs/{job_id}").text
    assert "The language is now French." in page
    assert "Language: French (you chose it)." in page_text(page)
    assert 'id="worth-checking-heading"' not in page  # the notice is answered
    assert "SECRET" not in caplog.text


def test_a_passage_the_page_reader_marked_keeps_its_language(web):
    """The detector gives no answer for the Tamil, so only the reader's mark says what voice to
    read it in. Its own mark is made again: Chinese letters in a Japanese document are Japanese."""
    elements = web.converter.output.result.elements
    elements[1].text, elements[1].lang = "இது ஒரு துகளின் திசைவேகம்.", "ta"
    detected = elements[1].model_copy(update={"id": "p1-e90", "order": 90})
    elements.append(
        detected.model_copy(update={"text": "速度変化率時間微分位置座標", "lang": "zh"})
    )
    job_id = convert(web, lang_source="detected", notices=[Notice(code="lang_detected")])
    for lang, marked in (("en", True), ("fr", True), ("ta", False)):
        assert post_language(web, job_id, lang).status_code == 303
        html = web.browser.get(f"/jobs/{job_id}/view").text
        assert ('<p id="p1-e1" lang="ta"' in html) is marked
    assert 'id="p1-e90" lang="zh"' in html
    assert post_language(web, job_id, "ja").status_code == 303
    assert '<p id="p1-e90">' in web.browser.get(f"/jobs/{job_id}/view").text


def test_only_a_listed_language_is_taken(web):
    job_id = convert(web)
    response = post_language(web, job_id, "javascript:alert(1)")
    assert response.status_code == 400
    assert stored(web, job_id).lang == "en"

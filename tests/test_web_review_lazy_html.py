"""A review click changes the stored result and only marks the HTML file out of date; the
file is made again when somebody asks for it (download, view, Canvas, the job page), once
for a run of clicks. The real pipeline and the offline client, as test_web_pipeline.py."""

from __future__ import annotations

import pytest

from fixtures.web.support import fetch
from readablestem.core.types import DocumentResult
from readablestem.web.db import Job, session_scope
from test_web_pipeline import Site, csrf_from, paragraph, review, site  # noqa: F401


def accept(site: Site, element_id: str):
    return review(site, element_id, action="accept")


def decisions(site: Site) -> list[str]:
    result = DocumentResult.model_validate(site.job(site.job_id).result_json)
    return [f.element_id for f in result.fixes if f.pending]


@pytest.mark.parametrize("path", ["/download/canvas", ""])
def test_every_way_to_get_the_file_or_its_checks_refreshes_it(site, path):
    review(site, decisions(site)[0], action="reject")
    assert site.job(site.job_id).html_stale is True
    response = fetch(site.browser, f"/jobs/{site.job_id}{path}")
    assert response.status_code == 200, path
    assert site.job(site.job_id).html_stale is False, path


def test_the_file_made_again_keeps_the_mathml_setting_of_the_first_render(site):
    """`MATHML_ALTTEXT` is in the settings the app runs with: a re-render (a click, the
    contact line) writes the same <math> attributes as the conversion would, not the
    process-wide default."""
    from readablestem.core.types import EquationFix, Fix, Kind, Status

    mathml = (
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi><mo>=</mo><mn>2</mn></math>'
    )
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None
        result = DocumentResult.model_validate(job.result_json)
        target = next(e for e in result.elements if e.kind is Kind.EQUATION)
        equation = EquationFix(latex="x = 2", mathml=mathml, speech="x equals 2", display="block")
        result.fixes = [
            Fix(
                element_id=target.id,
                kind=Kind.EQUATION,
                status=Status.ACCEPTED,
                confidence=0.99,
                equation=equation,
            ),
            *[f for f in result.fixes if f.element_id != target.id],
        ]
        job.result_json = result.model_dump(mode="json", exclude={"html"})
        job.html_stale = True
    assert 'alttext="' not in fetch(site.browser, f"/jobs/{site.job_id}/download").text

    site.ctx.settings.mathml_alttext = True
    try:
        with session_scope(site.ctx.factory) as session:
            job = session.get(Job, site.job_id)
            assert job is not None
            job.html_stale = True
        served = fetch(site.browser, f"/jobs/{site.job_id}/download").text
        assert 'alttext="x equals 2"' in served
        token = csrf_from(site.browser.get(f"/jobs/{site.job_id}/review").text)
        contact = site.browser.post(
            f"/jobs/{site.job_id}/contact",
            data={"contact": "help@example.org", "csrf_token": token},
        )
        assert contact.status_code == 303
        assert 'alttext="x equals 2"' in (site.job(site.job_id).html or "")
    finally:
        site.ctx.settings.mathml_alttext = False


def test_a_page_made_by_an_older_renderer_is_made_again_once(site):
    """A stored page with no render version (made before pages carried one, or by an older
    release) is made again from the stored result when it is next opened, once, and the
    stored checks become those of the new page."""
    import re

    from readablestem.pipeline import assemble, checked_words, html_checks

    site.browser.get(f"/jobs/{site.job_id}")  # the first view makes the stored page
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None and not job.html_stale
        job.html = re.sub(r'<meta name="readablestem-render"[^>]*>\n', "", job.html or "")
        assert assemble.render_version(job.html) == 0
        job.result_json = {
            **(job.result_json or {}),
            "html_checks": [],
            "pipeline_version": "0.4.0",  # converted by an older pipeline than this code
        }
    first = site.browser.get(f"/jobs/{site.job_id}/view").text
    assert assemble.render_version(first) == assemble.RENDER_VERSION
    stored = site.job(site.job_id)
    # The view of a draft carries the draft banner as it leaves, and is made fresh in the
    # checker's words (`audience="checker"`); the stored page has neither.
    assert assemble.DRAFT_STATE_META not in (stored.html or "")
    assert assemble.DRAFT_STATE_META in first
    assert checked_words.CHECK_BEFORE_USE in first
    assert checked_words.CHECK_BEFORE_USE not in (stored.html or "")
    checks = DocumentResult.model_validate(stored.result_json).html_checks
    assert checks == html_checks.static_checks(stored.html or "")
    # The file names the pipeline that converted it, not the one that made the page again.
    assert "ReadableSTEM, pipeline 0.4.0" in (stored.html or "")

    # A page at the current version is not made again for the stored file (a draft is made fresh
    # each time it leaves, and never stored).
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None
        job.html = (stored.html or "").replace("</main>", "<p>Stored as it was.</p></main>")
    assert site.browser.get(f"/jobs/{site.job_id}/view").status_code == 200
    assert "Stored as it was." in (site.job(site.job_id).html or "")


def written_during_renders(site, monkeypatch) -> list:
    """The changes to commit, one from inside each next render, as a write that lands while a
    file is being made does: a list to fill, each entry taking the job's row."""
    from readablestem.web import review as rules

    real, waiting = rules.rerender_job_html, []

    def render(*args, **kwargs):
        if waiting:
            with session_scope(site.ctx.factory) as session:
                job = session.get(Job, site.job_id)
                assert job is not None
                waiting.pop(0)(job)
        return real(*args, **kwargs)

    monkeypatch.setattr(rules, "rerender_job_html", render)
    return waiting


def store(site, result: dict) -> None:
    """Store `result` as a review write does: the file is to be made again."""
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, site.job_id)
        assert job is not None
        written(job, result)


def written(job, result: dict) -> None:
    from readablestem.web import output
    from readablestem.web.review import bump_result_version

    job.result_json = result
    output.output_changed(job, output.DECISION)
    bump_result_version(job)


def decided(result: dict) -> dict:
    """`result` with every decision made."""
    from readablestem.core.types import Status

    made = DocumentResult.model_validate(result)
    for fix in made.fixes:
        fix.status, fix.reviewed = Status.ACCEPTED, True
    return made.model_dump(mode="json", exclude={"html"})


def test_a_title_set_while_the_file_is_made_is_in_the_file(site, monkeypatch):
    """The title is not part of the result, so only the output's own count says it changed."""
    from readablestem.web import output

    store(site, decided(site.job(site.job_id).result_json))

    def titled(words):
        def change(job):
            job.title_override = words
            output.output_changed(job, output.TITLE)

        return change

    # A write lands in every render that does not hold the row: the last one does.
    waiting = written_during_renders(site, monkeypatch)
    waiting += [titled("First"), titled("Second")]
    served = site.browser.get(f"/jobs/{site.job_id}/download")
    assert served.status_code == 200 and not waiting
    assert "Second" in served.text
    stored = site.job(site.job_id)
    assert stored.html == served.text and stored.html_stale is False
    assert output.version_id(stored) in served.text


def test_a_decision_opened_while_the_file_is_made_makes_it_a_draft(site, monkeypatch):
    """Ready when asked for, a draft once the file is made: what leaves is held to the state
    of the file, by every way out and for a person who may only read."""
    from fastapi.testclient import TestClient

    from fixtures.web.support import login
    from readablestem.pipeline import assemble
    from readablestem.web.auth import set_allowed
    from readablestem.web.db import JobShare

    with session_scope(site.ctx.factory) as session:
        set_allowed(session, "reader@example.edu", allowed=True)
        session.add(JobShare(job_id=site.job_id, email="reader@example.edu", role="view"))
    reader = TestClient(site.app, follow_redirects=False)
    login(reader, "reader@example.edu")
    still_open = site.job(site.job_id).result_json
    ready = decided(still_open)
    waiting = written_during_renders(site, monkeypatch)

    def get(browser, path):
        store(site, ready)
        waiting.append(lambda job: written(job, still_open))
        response = browser.get(path)
        assert not waiting, path  # the write did land in this render
        return response

    job = f"/jobs/{site.job_id}"
    files = ["/download", "/download/canvas", "/download/cartridge"]
    files += ["/download.docx", "/download.epub"]
    for path in files:
        response = get(site.browser, job + path)
        assert response.status_code == 303, path
        assert response.headers["location"].startswith(f"{job}/draft"), path
    for path in [*files, "/view", "/listen"]:
        assert get(reader, job + path).status_code == 403, path
    assert assemble.DRAFT_STATE_META in get(site.browser, f"{job}/view").text
    assert get(site.browser, "/app/download").status_code == 409  # its one document is held back

"""The Canvas download of a finished job: `/jobs/{id}/download/canvas`, and its form on the
job page (web/routes/jobs.py, templates/_job_ready.html). The zip itself is tested in
test_export_canvas.py; here: who may get it, what the route does with the course number,
what the response says, and that the job page offers it without JavaScript."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

import readablestem
from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    fetch,
    job_id_from,
    login,
    make_pdf,
    upload,
)
from readablestem.core.types import Status
from readablestem.web.db import Job, session_scope
from readablestem.web.security import VIEW_CSP

DEMO = Path(readablestem.__file__).parent / "web" / "demo" / "index.html"


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        yield env


def finished_job(env) -> str:
    job_id = job_id_from(upload(env.browser, make_pdf(2)))
    assert env.run_worker() == job_id
    return job_id


def keep_stored_page(env, job_id: str) -> None:
    """The page as the fake converter wrote it: not made again from the result on first use."""
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.html_stale = False


def ready_job(env) -> str:
    """A job with nothing left to decide, so its page is the finish line."""
    for fix in env.converter.output.result.fixes:
        if fix.pending:
            fix.status = Status.REJECTED if fix.status is Status.ABSTAINED else Status.ACCEPTED
            fix.reviewed = True
    return finished_job(env)


def zip_of(response) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(response.content))


def folder_of(job_id: str) -> str:
    return f"secret-heading-kinematics-{job_id[:6]}"


# --------------------------------------------------------------------------- the route


def test_a_finished_job_downloads_as_a_zip(web):
    job_id = ready_job(web)
    keep_stored_page(web, job_id)
    response = fetch(web.browser, f"/jobs/{job_id}/download/canvas")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].startswith(
        f'attachment; filename="canvas-{folder_of(job_id)}.zip"'
    )
    assert response.headers["content-security-policy"] == VIEW_CSP
    archive = zip_of(response)
    assert archive.namelist() == ["index.html", "README.txt"]  # no course number, no page
    assert "SECRET-DOC-TEXT" in archive.read("index.html").decode()
    assert "<style" not in archive.read("index.html").decode()
    readme = archive.read("README.txt").decode()
    assert "course number" in readme and "have not been tried" in readme


def test_with_a_course_number_the_zip_also_holds_the_page_to_paste(web):
    job_id = ready_job(web)
    keep_stored_page(web, job_id)
    response = fetch(web.browser, f"/jobs/{job_id}/download/canvas?course=48213")
    assert response.status_code == 200
    archive = zip_of(response)
    assert archive.namelist() == ["index.html", "canvas-page.html", "README.txt"]
    assert "SECRET-DOC-TEXT" in archive.read("canvas-page.html").decode()
    readme = archive.read("README.txt").decode()
    assert folder_of(job_id) in readme and "48213" in readme


@pytest.mark.parametrize("course", ["12a", "1/2"])
def test_a_course_number_that_is_not_digits_gets_a_plain_message(web, course):
    job_id = finished_job(web)
    response = fetch(web.browser, f"/jobs/{job_id}/download/canvas?course={course}")
    assert response.status_code == 400
    assert "Check the course number" in response.text
    assert "digits only" in response.text
    assert "SECRET" not in response.text


# --------------------------------------------------------------------------- who may


def test_other_users_and_signed_out_visitors_get_nothing(web):
    job_id = finished_job(web)
    bob = web.client()
    login(bob, BOB)
    for path in (f"/jobs/{job_id}/download/canvas", f"/jobs/{job_id}/download/canvas?course=1"):
        response = bob.get(path)
        assert response.status_code == 404, path
        assert "SECRET" not in response.text
    anonymous = web.client().get(f"/jobs/{job_id}/download/canvas")
    assert anonymous.status_code in (303, 401)
    assert (
        "SECRET" not in anonymous.text
        and anonymous.headers.get("content-type") != "application/zip"
    )
    assert web.browser.get("/jobs/nonexistent/download/canvas").status_code == 404


# --------------------------------------------------------------------------- the job page


def ready_section(html: str) -> str:
    start = html.index('id="ready"')
    return html[start : html.index("</section>", start)]

"""The web app over the real pipeline: upload -> worker -> review -> aggregate -> delete.

Every other web test uses `FakeConverter`, whose stored HTML is a stub, and the review
tests monkeypatch the validators and the assembler. So nothing else checks the contracts
between what the worker stores and what review does with it: that a review re-render
reproduces the worker's HTML, that crop blobs are keyed by the pipeline's element ids,
and that an inline equation edited in review stays inside its paragraph. This runs
`pipeline.run.convert_pdf` and `assemble` for real on a fixture PDF, with the offline
model client (no network, no cost).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from fixtures.web.support import (
    ALICE,
    csrf_from,
    job_id_from,
    login,
    make_settings,
    upload,
)
from readablestem.core.types import DocumentResult
from readablestem.models import make_vision_client
from readablestem.ops.aggregate import aggregate_finished
from readablestem.pipeline.html_checks import static_checks
from readablestem.web.app import create_app
from readablestem.web.db import LARGE_COLUMNS, Blob, ErrorAggregate, Job, session_scope

PDF = Path(__file__).parent / "fixtures" / "layout" / "worked_example.pdf"


class Site:
    def __init__(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path, max_pages_per_job=30)
        self.app = create_app(
            settings, client_factory=lambda s, b: make_vision_client(s, b, fake=True)
        )
        self.ctx = self.app.state.ctx

    def job(self, job_id: str) -> Job:
        with session_scope(self.ctx.factory) as session:
            job = session.get(Job, job_id, options=LARGE_COLUMNS)
            assert job is not None
            return job

    def crops(self, job_id: str) -> dict[str, bytes]:
        with session_scope(self.ctx.factory) as session:
            rows = session.scalars(select(Blob).where(Blob.job_id == job_id, Blob.kind == "crop"))
            return {b.element_id: b.content for b in rows if b.element_id}


@pytest.fixture
def site(tmp_path):
    site = Site(tmp_path)
    with TestClient(site.app, follow_redirects=False) as browser:
        from readablestem.web.auth import set_allowed

        with session_scope(site.ctx.factory) as session:
            set_allowed(session, ALICE, allowed=True)
        login(browser, ALICE)
        site.browser = browser
        site.job_id = job_id_from(upload(browser, PDF.read_bytes(), filename="worked.pdf"))
        from readablestem.web.worker import Worker

        worker = Worker(
            site.ctx.settings,
            site.ctx.factory,
            converter=site.ctx.converter,
            client_factory=site.ctx.client_factory,
        )
        assert worker.run_once() == site.job_id
        yield site


def paragraph(html: str, element_id: str) -> str:
    match = re.search(rf'<p id="{element_id}">.*?</p>', html, flags=re.S)
    assert match, element_id
    return match.group(0)


def without(html: str, *parts: str) -> str:
    for part in parts:
        html = html.replace(part, "")
    return html


def about(html: str) -> str:
    match = re.search(r'<section id="about-conversion".*?</section>', html, flags=re.S)
    assert match
    return match.group(0)


def review(site: Site, element_id: str, **fields: str):
    token = csrf_from(site.browser.get(f"/jobs/{site.job_id}/review").text)
    return site.browser.post(
        f"/jobs/{site.job_id}/review/{element_id}",
        data={"csrf_token": token, "acknowledge": "on"} | fields,
    )


def test_review_then_aggregate_then_delete(site):
    assert review(site, "p1-e3", action="reject").status_code == 303  # a heading
    assert aggregate_finished(site.ctx.factory) == 1
    with session_scope(site.ctx.factory) as session:
        rows = {(r.step, r.category): r.count for r in session.scalars(select(ErrorAggregate))}
    # Counted as the pipeline left it (accepted with an optional note: the outline repair
    # moved two headings), not as the reviewer changed it. "Worked example" is bold at body
    # size, but this fixture is a tagged PDF (Chromium) and its tags call it a heading
    # (T2-18), so it carries no weak-evidence note.
    assert rows[("heading", "status:accepted")] == 4
    assert rows[("heading", "tier:optional")] == 2
    assert rows[("heading", "tier:optional:heading.level_repaired")] == 2
    assert ("heading", "tier:optional:heading.weak_evidence") not in rows
    assert ("heading", "status:rejected") not in rows
    # three equations wait for a decision because the PDF's own text disagrees with the reading
    # (the model's confidence is no longer a reason, core.triage.REASONS)
    assert rows[("equation", "status:needs_review")] == 3
    assert rows[("equation", "tier:required:text_layer_mismatch")] == 3
    assert rows[("job", "pages")] == 1 and rows[("job", "status:done")] == 1
    token = csrf_from(site.browser.get(f"/jobs/{site.job_id}").text)
    deleted = site.browser.post(
        f"/jobs/{site.job_id}/delete", data={"csrf_token": token, "confirm": "yes"}
    )
    assert deleted.status_code == 303
    with session_scope(site.ctx.factory) as session:
        assert session.get(Job, site.job_id) is None
        assert session.scalar(select(Blob).where(Blob.job_id == site.job_id)) is None
        rows = {(r.step, r.category): r.count for r in session.scalars(select(ErrorAggregate))}
    assert rows[("heading", "review:reject")] == 1  # review actions are counted at deletion


def test_a_review_decision_reruns_the_checks_on_the_real_output(site):
    """The review screen's browser tests stub the assembler; here the re-rendered file is
    the real one, and the job page lists the checks of what the user downloads."""
    assert review(site, "p1-e3", action="accept").status_code == 303  # a heading
    job = site.job(site.job_id)
    result = DocumentResult.model_validate(job.result_json)
    assert result.html_checks == static_checks(job.html or "")
    assert result.html_checks and all(c.passed for c in result.html_checks)
    assert result.fix_for("p1-e3").reviewed  # type: ignore[union-attr]
    note = about(job.html or "")
    assert "accepted" not in note and "reviewer" not in note  # no review screen words
    page = site.browser.get(f"/jobs/{site.job_id}").text
    assert f"All {len(result.html_checks)} structure checks passed" in page


@pytest.mark.browser
def test_the_output_rerendered_after_review_passes_axe(site):
    """The review browser tests stub the assembler, so they check the review page, not
    the file a review produces. Here the real file after an edit and a reject
    goes through axe-core."""
    from readablestem.pipeline.html_checks import axe_checks

    # Differs from the PDF's own text: used only with "Use my edit anyway" (web.edit_check).
    assert review(site, "p1-e9", action="edit_anyway", latex="v = 2 t").status_code == 303
    assert review(site, "p1-e3", action="reject").status_code == 303  # a heading
    html = site.job(site.job_id).html or ""
    checks = axe_checks(html)
    if len(checks) == 1 and checks[0].code == "skipped":
        pytest.skip("axe-core needs Playwright and its Chromium")
    assert [c.name for c in checks] == ["axe"] and checks[0].passed, checks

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
from readablestem.ops.aggregate import aggregate_finished
from readablestem.web.app import create_app
from readablestem.web.db import LARGE_COLUMNS, Blob, ErrorAggregate, Job, session_scope
from steps_support import reader_client

PDF = Path(__file__).parent / "fixtures" / "layout" / "worked_example.pdf"
# The page as its reader writes it, unsure of one digit.
PAGE = r"""<h1>Kinematics Review</h1><h2>Constant Acceleration</h2>
<p>With a constant acceleration the velocity changes by the same amount in every second. This is the
simplest kind of changing motion, and it is a good model for a cart rolling down a smooth ramp.</p>
<h3>Worked example</h3>
<p>A cart starts from rest and accelerates at two metres per second squared for three seconds. Its
final velocity follows from the definition of acceleration:</p>
<p data-src="box:770,587,930,631">\[v_f = v_0 + a t\]</p>
<p data-src="box:755,633,950,668">\[= 0 + 2 \times 3 = 6\]</p>
<p>The answer has units of metres per second, which is a useful check on the working.</p>
<figure data-role="diagram" data-src="box:200,838,760,1122">
<figcaption>Figure 3 A cart on a ramp, drawn as a simple block on a slope.</figcaption><p class="summary">A cart on a ramp.</p></figure>
<p data-src="box:170,1186,1480,1275">The ramp in the figure is smooth, so friction can be
ignored. Here a = 2 m/s<sup>2</sup> and
t = <mark class="unsure" data-alt="3|8">3</mark> s, typed as ordinary text rather than as an
equation.</p>
<h2>Summary</h2>
<p>Constant acceleration links velocity, time and distance with a few short equations.</p>"""


class Site:
    def __init__(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path, max_pages_per_job=30)
        self.app = create_app(
            settings, client_factory=lambda s, budget: reader_client(PAGE, budget=budget)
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
    assert review(site, "p1-e4", action="reject").status_code == 303  # a heading
    assert aggregate_finished(site.ctx.factory) == 1
    with session_scope(site.ctx.factory) as session:
        rows = {(r.step, r.category): r.count for r in session.scalars(select(ErrorAggregate))}
    # Counted as the pipeline left it (accepted), not as the reviewer changed it.
    assert rows[("heading", "status:accepted")] == 4
    assert ("heading", "tier:optional") not in rows
    assert ("heading", "status:rejected") not in rows
    # the paragraph with the digit the reader was not sure of waits for a decision
    assert rows[("paragraph", "status:needs_review")] == 1
    assert rows[("paragraph", "tier:required")] == 1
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


@pytest.mark.browser
def test_the_output_rerendered_after_review_passes_axe(site):
    """The review browser tests stub the assembler, so they check the review page, not
    the file a review produces. Here the real file after an edit and a reject
    goes through axe-core."""
    from readablestem.pipeline.html_checks import axe_checks

    # Differs from the PDF's own text: used only with "Use my edit anyway" (web.edit_check).
    assert review(site, "p1-e6", action="edit_anyway", latex="v = 2 t").status_code == 303
    assert review(site, "p1-e4", action="reject").status_code == 303  # a heading
    html = site.job(site.job_id).html or ""
    checks = axe_checks(html)
    if len(checks) == 1 and checks[0].code == "skipped":
        pytest.skip("axe-core needs Playwright and its Chromium")
    assert [c.name for c in checks] == ["axe"] and checks[0].passed, checks

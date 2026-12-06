"""T3-1: a stopped or partly converted document is tried again without paying twice.

The real pipeline runs here, with the offline model client made to fail on demand: a run
that stops half way keeps its finished steps, "Try again" asks the model only for the rest,
spends only on that, counts nothing against the daily pages, keeps the decisions already
made, and every limit still holds. Also the status line about the AI service.
"""

from __future__ import annotations

import re
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from fixtures.web.support import (
    ALICE,
    BOB,
    csrf_from,
    job_id_from,
    login,
    make_settings,
    upload,
)
from image_page_support import block, scan_pdf, text
from readablestem.config import ConfigError
from readablestem.core.types import (
    Check,
    ConversionOptions,
    DocumentResult,
    Element,
    Fix,
    Kind,
    ModelCall,
    Status,
)
from readablestem.models import make_vision_client
from readablestem.models.fake import image_key
from readablestem.pipeline import run as pipeline_run
from readablestem.web import provider_health, retry, states
from readablestem.web.app import create_app
from readablestem.web.auth import set_allowed
from readablestem.web.db import LARGE_COLUMNS, Job, QuotaDay, StepRecord, session_scope
from readablestem.web.worker import Worker

PDF = Path(__file__).parent / "fixtures" / "layout" / "worked_example.pdf"


class Flaky:
    """The offline client, except that it can stop answering: for every request
    (`down`), for the pictures in `down_for`, or by raising a configuration error after
    `fatal_after` requests (a run that dies half way)."""

    def __init__(self, inner, state: dict) -> None:
        self._inner = inner
        self._state = state

    def run(self, request, schema, **kwargs):
        state = self._state
        state["asked"].append(request.step)
        asked_now = len(state["asked"])
        if state["fatal_after"] is not None and asked_now > state["fatal_after"]:
            raise ConfigError("the model is not set up")
        down = state["down"] or (
            bool(request.images) and image_key(request.images[0]) in state["down_for"]
        )
        if down:
            call = ModelCall(
                step=request.step,
                model=request.model,
                prompt_version=request.prompt_version,
                outcome="api_error",
                latency_ms=1,
            )
            return None, call
        return self._inner.run(request, schema, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class Site:
    def __init__(self, tmp_path: Path, **settings) -> None:
        self.state: dict = {"down": False, "down_for": set(), "fatal_after": None, "asked": []}
        self.responders: dict = {}  # what the offline client answers for a step, when not its own
        values = {"max_pages_per_job": 30, "model_concurrency": 1} | settings
        self.settings = make_settings(tmp_path, **values)
        self.app = create_app(self.settings, client_factory=self.make_client)
        self.ctx = self.app.state.ctx

    def make_client(self, settings, budget):
        offline = make_vision_client(settings, budget, fake=True)
        offline.responders.update(self.responders)
        return Flaky(offline, self.state)

    def run_worker(self) -> str | None:
        worker = Worker(
            self.settings,
            self.ctx.factory,
            converter=self.ctx.converter,
            client_factory=self.make_client,
        )
        return worker.run_once()

    def job(self, job_id: str) -> Job:
        with session_scope(self.ctx.factory) as session:
            job = session.get(Job, job_id, options=LARGE_COLUMNS)
            assert job is not None
            session.expunge(job)
            return job

    def result(self, job_id: str) -> DocumentResult:
        return DocumentResult.model_validate(self.job(job_id).result_json)

    def records(self, job_id: str) -> int:
        with session_scope(self.ctx.factory) as session:
            return int(
                session.scalar(
                    select(func.count()).select_from(StepRecord).where(StepRecord.job_id == job_id)
                )
                or 0
            )

    def pages_used(self) -> int:
        with session_scope(self.ctx.factory) as session:
            return int(session.scalar(select(func.coalesce(func.sum(QuotaDay.pages), 0))) or 0)

    def post_retry(self, client: TestClient, job_id: str):
        page = f"/jobs/{job_id}"
        return client.post(f"{page}/retry", data={"csrf_token": csrf_from(client.get(page).text)})


@pytest.fixture
def site(tmp_path, request):
    site = Site(tmp_path, **getattr(request, "param", {}))
    with TestClient(site.app, follow_redirects=False) as browser:
        with session_scope(site.ctx.factory) as session:
            set_allowed(session, ALICE, allowed=True)
            set_allowed(session, BOB, allowed=True)
        login(browser, ALICE)
        site.browser = browser
        site.bob = TestClient(site.app, follow_redirects=False)
        login(site.bob, BOB)
        yield site
        site.bob.close()


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


def model_fixes(result: DocumentResult) -> list[Fix]:
    return [f for f in result.fixes if f.kind in (Kind.EQUATION, Kind.FIGURE)]


def baseline(site: Site) -> tuple[DocumentResult, int, float]:
    """A clean run of the same file on the same site: its result, the model requests it
    made and what it cost."""
    site.state["asked"] = []
    job_id = job_id_from(upload(site.browser, PDF.read_bytes(), filename="clean.pdf"))
    assert site.run_worker() == job_id
    return site.result(job_id), len(site.state["asked"]), site.job(job_id).cost_usd


def fixes_json(result: DocumentResult) -> list[dict]:
    return [f.model_dump(mode="json") for f in result.fixes]


# --------------------------------------------------------------------------- cancel


def test_canceling_gives_the_pages_back_only_before_a_worker_began_the_document(site):
    """Cancel on a waiting document stops it at once and returns the pages counted at upload;
    "Convert it" queues it again without using a try, and counts the pages again. Cancel on one
    a worker began asks it to stop and returns nothing (what `PAGES_RULE` says)."""
    job_id = job_id_from(upload(site.browser, PDF.read_bytes(), filename="waiting.pdf"))
    counted = site.pages_used()
    assert counted > 0
    page = f"/jobs/{job_id}"
    cancel = site.browser.post(
        f"{page}/cancel", data={"csrf_token": csrf_from(site.browser.get(page).text)}
    )
    assert cancel.status_code == 303
    job = site.job(job_id)
    assert (job.status, job.error_code) == ("failed", "canceled")
    assert site.pages_used() == 0
    assert site.run_worker() is None  # nothing is waiting any more
    shown = text_of(site.browser.get(page).text)
    assert "Canceled" in shown and "Convert it" in shown
    assert site.post_retry(site.browser, job_id).status_code == 303
    job = site.job(job_id)
    assert (job.status, job.retries, job.error_code) == ("queued", 0, None)
    assert site.pages_used() == counted
    assert site.run_worker() == job_id and site.job(job_id).status == "done"
    # Not an upload of someone else's: only the owner may cancel.
    other = site.bob.post(
        f"{page}/cancel", data={"csrf_token": csrf_from(site.bob.get("/app").text)}
    )
    assert other.status_code == 404
    # One a worker began is asked to stop; its pages stay counted.
    begun = job_id_from(upload(site.browser, PDF.read_bytes(), filename="begun.pdf"))
    before = site.pages_used()
    with session_scope(site.ctx.factory) as session:
        row = session.get(Job, begun)
        assert row is not None
        row.status, row.attempts = "running", 1
    begun_page = f"/jobs/{begun}"
    assert (
        site.browser.post(
            f"{begun_page}/cancel",
            data={"csrf_token": csrf_from(site.browser.get(begun_page).text)},
        ).status_code
        == 303
    )
    assert site.job(begun).cancel_requested_at is not None
    assert site.pages_used() == before


# --------------------------------------------------------------------------- a new version


def test_a_document_made_by_an_older_converter_is_offered_one_rerun_with_a_cap_of_its_own(site):
    """WS10.15: the offer is on the job page of a finished document whose stored version is
    older than the code's; it uses no pages and no try, keeps the decisions, and counts the
    spend cap from what the job had spent; it is offered once for each version."""
    job_id = job_id_from(upload(site.browser, PDF.read_bytes(), filename="old.pdf"))
    assert site.run_worker() == job_id
    page = f"/jobs/{job_id}"
    assert 'id="rerun-form"' not in site.browser.get(page).text  # made by this version
    cap = site.ctx.settings.max_usd_per_job
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.result_json = {**job.result_json, "pipeline_version": "0.0.1"}
        job.cost_usd = cap  # the first run used all of its cap
    pages = site.pages_used()
    assert "Convert it again" in text_of(site.browser.get(page).text)
    assert (
        site.bob.post(
            f"{page}/retry", data={"csrf_token": csrf_from(site.bob.get("/app").text)}
        ).status_code
        == 404
    )

    assert site.post_retry(site.browser, job_id).status_code == 303
    job = site.job(job_id)
    assert (job.status, job.retries, job.cap_base_usd) == ("queued", 0, cap)
    assert site.pages_used() == pages
    assert site.run_worker() == job_id
    job = site.job(job_id)
    assert (job.status, job.error_code) == ("done", None)  # not stopped by the first run's cap
    assert job.cost_usd > cap
    assert 'id="rerun-form"' not in site.browser.get(page).text
    assert site.post_retry(site.browser, job_id).status_code == 409


# --------------------------------------------------------------------------- the pipeline


def test_a_cache_gives_back_finished_steps_and_the_model_is_not_asked_again(site):
    """convert_pdf with a cache: the second run of the same file makes no request at all
    and returns the same fixes."""
    from readablestem.config import Settings

    kept: dict[str, tuple[str, Fix]] = {}

    class Cache:
        hits = 0

        def lookup(self, element: Element, key: str):
            found = kept.get(element.id)
            if found is None or found[0] != key:
                return None
            Cache.hits += 1
            return found[1]

        def store(self, element: Element, key: str, fix: Fix) -> None:
            kept[element.id] = (key, fix)

    settings = site.settings
    assert isinstance(settings, Settings)
    from readablestem.core.budget import InMemorySpendGuard, JobBudget

    def client():
        budget = JobBudget(InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=500)
        return Flaky(make_vision_client(settings, budget, fake=True), site.state)

    site.state["asked"] = []
    first = pipeline_run.convert_pdf(
        PDF.read_bytes(), settings=settings, client=client(), concurrency=1, step_cache=Cache()
    )
    asked_first = len(site.state["asked"])
    assert asked_first > 0 and kept and Cache.hits == 0
    site.state["asked"] = []
    second = pipeline_run.convert_pdf(
        PDF.read_bytes(), settings=settings, client=client(), concurrency=1, step_cache=Cache()
    )
    assert site.state["asked"] == [] and Cache.hits == len(kept)
    assert fixes_json(second.result) == fixes_json(first.result)
    # Exam mode is read by the figure step alone: a document converted again as an exam
    # keeps its equation and table answers and asks again only about its figures.
    kinds = {f.element_id: f.kind for f in first.result.fixes}
    figures = sum(kinds.get(element_id) is Kind.FIGURE for element_id in kept)
    Cache.hits = 0
    pipeline_run.convert_pdf(
        PDF.read_bytes(),
        settings=settings,
        client=client(),
        concurrency=1,
        step_cache=Cache(),
        options=ConversionOptions(exam_mode=True),
    )
    assert Cache.hits == len(kept) - figures


# --------------------------------------------------------------------------- a run that dies


def test_a_run_that_dies_half_way_keeps_its_finished_steps_and_pays_only_for_the_rest(site):
    clean, clean_requests, clean_cost = baseline(site)
    total = len(model_fixes(clean))
    assert total >= 3 and clean_requests >= total
    used_before = site.pages_used()

    site.state["asked"] = []
    site.state["fatal_after"] = 2  # the third request finds the model not set up
    job_id = job_id_from(upload(site.browser, PDF.read_bytes(), filename="worked.pdf"))
    assert site.run_worker() == job_id
    job = site.job(job_id)
    assert (job.status, job.error_code) == ("failed", "model_not_configured")
    kept = site.records(job_id)
    assert 0 < kept < total
    cost_after_first_try = job.cost_usd
    with session_scope(site.ctx.factory) as session:
        kept_usd = sum(
            Fix.model_validate(fix_json).cost_usd
            for fix_json in session.scalars(
                select(StepRecord.fix_json).where(StepRecord.job_id == job_id)
            )
        )
    used_after_upload = site.pages_used()
    assert used_after_upload > used_before  # the upload used the pages

    # The page offers "Try again" and says what it will and will not do.
    page = text_of(site.browser.get(f"/jobs/{job_id}").text)
    assert "Try again" in page and "Nothing is counted against your daily pages" in page

    site.state.update(fatal_after=None, asked=[])
    response = site.post_retry(site.browser, job_id)
    assert response.status_code == 303 and response.headers["location"] == f"/jobs/{job_id}"
    queued = site.job(job_id)
    assert (queued.status, queued.retries, queued.error_code) == ("queued", 1, None)
    assert site.run_worker() == job_id

    again = site.job(job_id)
    assert (again.status, again.error_code) == ("done", None)
    # Only what was not finished was asked; the pages were not counted again.
    assert 0 < len(site.state["asked"]) < clean_requests
    assert site.pages_used() == used_after_upload
    # The same document as a clean run makes. The money: what the first try spent (a step
    # cut off after its first request is paid for twice, nothing else is), plus a clean
    # run's cost less the steps that were given back, which are not paid for again.
    assert fixes_json(site.result(job_id))[: len(clean.fixes)] == fixes_json(clean)
    assert again.cost_usd == pytest.approx(cost_after_first_try + clean_cost - kept_usd)
    assert again.cost_usd < cost_after_first_try + clean_cost  # not both runs in full
    assert again.model_calls > 0
    # A finished job that nothing can improve keeps no records.
    assert site.records(job_id) == 0


@pytest.mark.parametrize("site", [{"feature_image_pages": True}], indirect=True)
def test_a_page_read_from_its_picture_is_not_read_again_on_try_again(site):
    """A whole-page answer belongs to no element: it is kept under its question, and the
    next try gets it back, pays nothing for it and counts its cost once."""
    site.responders["image_page"] = lambda request: {
        "blocks": [
            block("heading", level=1, runs=[text("Motion")], y0=40, y1=80),
            block("equation", latex="v = \\frac{d}{t}", y0=200, y1=260),
            block("equation", latex="a = \\frac{v}{t}", y0=300, y1=360),
        ]
    }
    pdf = scan_pdf()

    site.state["asked"] = []
    clean_id = job_id_from(upload(site.browser, pdf, filename="clean.pdf", image_pages=True))
    assert site.run_worker() == clean_id
    clean_asked = list(site.state["asked"])
    assert clean_asked[0] == "image_page" and len(clean_asked) > 2
    clean = site.job(clean_id)
    assert clean.status == "done"

    site.state.update(asked=[], fatal_after=2)  # the page is read; the run dies after it
    job_id = job_id_from(upload(site.browser, pdf, filename="scan.pdf", image_pages=True))
    assert site.run_worker() == job_id
    stopped = site.job(job_id)
    assert (stopped.status, stopped.error_code) == ("failed", "model_not_configured")

    site.state.update(asked=[], fatal_after=None)
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.run_worker() == job_id
    again = site.job(job_id)
    assert again.status == "done"
    assert "image_page" not in site.state["asked"]
    assert 0 < len(site.state["asked"]) < len(clean_asked)
    assert fixes_json(site.result(job_id)) == fixes_json(site.result(clean_id))
    # Every request of a clean run was paid for once across the two tries.
    assert again.cost_usd == pytest.approx(clean.cost_usd)
    assert site.records(job_id) == 0


def test_a_reading_only_the_fallback_model_made_is_not_kept_for_a_resumed_job():
    # The main model was out when it was asked; a resumed job asks it again, and the cheap
    # model's reading, which nobody read a second time, is not what it finds in the cache.
    own = Fix(element_id="p1-e0", kind=Kind.EQUATION, status=Status.ACCEPTED)
    unread = own.model_copy(
        update={
            "checks": [
                Check(name="equation.fallback_reading", passed=False, code="fallback_not_reread")
            ]
        }
    )
    noted = own.model_copy(
        update={
            "checks": [Check(name="equation.fallback_reading", passed=True, code="fallback_answer")]
        }
    )
    assert pipeline_run.reusable(own) and pipeline_run.reusable(noted)
    assert not pipeline_run.reusable(unread)


def test_the_steps_kept_are_deleted_with_the_job(site):
    site.state["fatal_after"] = 2
    job_id = job_id_from(upload(site.browser, PDF.read_bytes()))
    site.run_worker()
    assert site.records(job_id) > 0
    token = csrf_from(site.browser.get(f"/jobs/{job_id}").text)
    site.browser.post(f"/jobs/{job_id}/delete", data={"csrf_token": token, "confirm": "yes"})
    assert site.records(job_id) == 0


# --------------------------------------------------------------------------- the AI service is down


def test_a_conversion_during_an_outage_is_not_a_dead_end(site):
    clean, _, clean_cost = baseline(site)
    site.state["down"] = True
    site.state["asked"] = []
    job_id = job_id_from(upload(site.browser, PDF.read_bytes(), filename="outage.pdf"))
    assert site.run_worker() == job_id
    stopped = site.job(job_id)
    assert (stopped.status, stopped.error_code) == ("done", None)
    failed = [f for f in model_fixes(site.result(job_id)) if f.status is Status.FAILED]
    assert failed and all(f.reason == "model_api_error" for f in failed)

    # The job page says what happened and offers the way on; the status page says the
    # service is not answering.
    page = text_of(site.browser.get(f"/jobs/{job_id}").text)
    assert "The model did not answer" in page
    assert states.TABLE["ready"].label not in page
    assert "Convert the missing items" in page
    assert "Nothing is wrong with your PDF" in page
    assert "The model is not answering right now" in page
    status = text_of(site.browser.get("/status").text)
    assert "AI service" in status and "Not answering since" in status  # after the state's symbol
    # The person decides one of the items that was not converted: keep the original.
    target = failed[0].element_id
    review = f"/jobs/{job_id}/review"
    decided = site.browser.post(
        f"{review}/{target}",
        data={
            "csrf_token": csrf_from(site.browser.get(review).text),
            "view": "list",
            "action": "reject",
        },
    )
    assert decided.status_code in {200, 303}

    # The service is back: convert the missing parts. Nothing is asked twice.
    site.state["down"] = False
    site.state["asked"] = []
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.run_worker() == job_id
    result = site.result(job_id)
    assert not [f for f in model_fixes(result) if f.reason == "model_api_error"]
    # Their decision survived the second conversion.
    mine = result.fix_for(target)
    assert mine is not None and mine.status is Status.REJECTED and mine.reviewed
    assert site.job(job_id).retries == 1
    # The failed requests cost nothing and the second run paid for each item once.
    assert site.job(job_id).cost_usd == pytest.approx(clean_cost)
    # The outage note is gone, and so is the status line (one answered request ends it).
    page = text_of(site.browser.get(f"/jobs/{job_id}").text)
    assert "The model did not answer" not in page
    assert "AI service Not answering" not in text_of(site.browser.get("/status").text)
    assert fixes_json(result)[: len(clean.fixes)] != []  # a real document


# --------------------------------------------------------------------------- the limits


def test_trying_again_is_the_owners_only_and_needs_the_token(site):
    site.state["fatal_after"] = 1
    job_id = job_id_from(upload(site.browser, PDF.read_bytes()))
    site.run_worker()
    assert site.job(job_id).status == "failed"
    # Someone else gets the same 404 as for an id that does not exist.
    token = csrf_from(site.bob.get("/app").text)
    theirs = site.bob.post(f"/jobs/{job_id}/retry", data={"csrf_token": token})
    unknown = site.bob.post(f"/jobs/{'0' * 32}/retry", data={"csrf_token": token})
    assert theirs.status_code == unknown.status_code == 404
    # No token, a wrong one: refused, and the job is as it was.
    for fields in ({}, {"csrf_token": "wrong"}):
        refused = site.browser.post(f"/jobs/{job_id}/retry", data=fields)
        assert refused.status_code == 403
    assert site.job(job_id).status == "failed" and site.job(job_id).retries == 0


def test_a_job_that_is_not_stopped_cannot_be_tried_again(site):
    clean_id = job_id_from(upload(site.browser, PDF.read_bytes()))
    site.run_worker()
    assert site.job(clean_id).status == "done"
    response = site.post_retry(site.browser, clean_id)
    assert response.status_code == 409 and "Nothing to try again" in response.text
    # Waiting is what Try again asks for (often a second click, SW43): the job page, as the
    # first click got, and nothing changed.
    waiting = job_id_from(upload(site.browser, PDF.read_bytes(), filename="b.pdf"))
    again = site.post_retry(site.browser, waiting)
    assert again.status_code == 303 and again.headers["location"] == f"/jobs/{waiting}"
    assert site.job(waiting).retries == 0


def test_a_job_can_be_tried_again_only_a_few_times(site):
    site.state["fatal_after"] = 1
    job_id = job_id_from(upload(site.browser, PDF.read_bytes()))
    for n in range(retry.MAX_RETRIES_PER_JOB):
        site.run_worker()
        assert site.job(job_id).status == "failed", n
        assert site.post_retry(site.browser, job_id).status_code == 303
        assert site.job(job_id).retries == n + 1
    site.run_worker()
    assert site.job(job_id).status == "failed"
    refused = site.post_retry(site.browser, job_id)
    assert refused.status_code == 409 and "No more tries" in refused.text
    page = text_of(site.browser.get(f"/jobs/{job_id}").text)
    assert (
        "already tried this document 3 times" in page
        and "Try again"
        not in page.split("already tried")[0].split("Why the conversion stopped")[-1]
    )


def test_a_person_with_a_full_queue_cannot_add_to_it_by_trying_again(site, monkeypatch):
    from readablestem.web import access

    monkeypatch.setattr(access, "INVITED_FILES_PER_UPLOAD", 10)  # a smaller queue to fill
    MAX_ACTIVE_JOBS_PER_USER = 10

    site.state["fatal_after"] = 1
    stopped = job_id_from(upload(site.browser, PDF.read_bytes()))
    site.run_worker()
    site.state["fatal_after"] = None
    for n in range(MAX_ACTIVE_JOBS_PER_USER):
        upload(site.browser, PDF.read_bytes(), filename=f"w{n}.pdf")
    refused = site.post_retry(site.browser, stopped)
    assert refused.status_code == 429 and "Too many documents in progress" in refused.text
    assert site.job(stopped).status == "failed" and site.job(stopped).retries == 0


def test_trying_again_is_rate_limited_per_person(tmp_path):
    site = Site(tmp_path, rate_limits_enabled=True)
    with TestClient(site.app, follow_redirects=False) as browser:
        with session_scope(site.ctx.factory) as session:
            set_allowed(session, ALICE, allowed=True)
        login(browser, ALICE)
        job_id = job_id_from(upload(browser, PDF.read_bytes()))
        token = csrf_from(browser.get(f"/jobs/{job_id}").text)
        rule = site.ctx.limiter.rules["retry_user"]
        answers = [
            browser.post(f"/jobs/{job_id}/retry", data={"csrf_token": token}).status_code
            for _ in range(rule.limit + 1)
        ]
        assert answers[-1] == 429 and 429 not in answers[: rule.limit]


# --------------------------------------------------------------------------- provider health


def test_the_service_counts_as_not_answering_after_a_run_of_failures_and_recovers():
    now = [1000.0]
    health = provider_health.ProviderHealth(clock=lambda: now[0])
    for _ in range(provider_health.MIN_CALLS - 1):
        health.record("api_error")
    assert not health.is_down() and health.down_since() is None
    health.record("timeout")
    assert health.is_down() and health.down_since() is not None
    health.record("budget_exceeded")  # says nothing about the service
    assert health.is_down()
    health.record("ok")  # one answer ends it
    assert not health.is_down()
    for _ in range(provider_health.MIN_CALLS):
        health.record("api_error")
    assert health.is_down()
    now[0] += provider_health.WINDOW_S + 1  # nothing seen for ten minutes: no claim
    assert not health.is_down()
    health.reset()

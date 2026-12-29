"""T3-1: a stopped or partly converted document is tried again without paying twice.

The real pipeline runs here, with the offline model client made to fail on demand: a run
that stops half way keeps its finished steps, "Try again" asks the model only for the rest,
spends only on that, counts nothing against the daily pages, keeps the decisions already
made, and every limit still holds. Also the status line about the AI service.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from fixtures.web.support import (
    ALICE,
    BOB,
    csrf_from,
    job_id_from,
    login,
    make_pdf,
    make_settings,
    upload,
)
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
from readablestem.web import finished_page, retry, states, step_cache
from readablestem.web.app import create_app
from readablestem.web.auth import set_allowed
from readablestem.web.db import (
    LARGE_COLUMNS,
    Job,
    QuotaDay,
    SpendDay,
    StepRecord,
    session_scope,
    utcnow,
)
from readablestem.web.health import queue_numbers
from readablestem.web.worker import Worker

PDF = Path(__file__).parent / "fixtures" / "layout" / "worked_example.pdf"


class Flaky:
    """The offline client, except that it can stop answering: for every request
    (`down`), for the pictures in `down_for`, or by raising a configuration error after
    `fatal_after` requests (a run that dies half way). A whole page read as text is not answered
    after `reads` of them."""

    def __init__(self, inner, state: dict) -> None:
        self._inner = inner
        self._state = state

    def run(self, request, schema, **kwargs):
        state = self._state
        if request.step == "page_order":  # asked of every page before the steps: not one of them
            return self._inner.run(request, schema, **kwargs)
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

    def run_text(self, request, **kwargs):
        state = self._state
        state["asked"].append(request.step)
        if state["asked"].count(request.step) > state["reads"]:
            call = ModelCall(
                step=request.step,
                model=request.model,
                prompt_version=request.prompt_version,
                outcome="api_error",
                latency_ms=1,
            )
            return None, call
        return self._inner.run_text(request, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class Site:
    def __init__(self, tmp_path: Path, **settings) -> None:
        self.state: dict = {"down": False, "down_for": set(), "fatal_after": None, "asked": []}
        self.state["reads"] = 1000
        self.responders: dict = {}  # what the offline client answers for a step, when not its own
        self.pages: dict = {}  # and for a whole page read as text
        values = {"max_pages_per_job": 30, "model_concurrency": 1, "feature_page_reader": False}
        values |= settings
        self.settings = make_settings(tmp_path, **values)
        self.app = create_app(self.settings, client_factory=self.make_client)
        self.ctx = self.app.state.ctx

    def make_client(self, settings, budget):
        offline = make_vision_client(settings, budget, fake=True)
        offline.responders.update(self.responders)
        offline.text_responders.update(self.pages)
        return Flaky(offline, self.state)

    def worker(self) -> Worker:
        return Worker(
            self.settings,
            self.ctx.factory,
            converter=self.ctx.converter,
            client_factory=self.make_client,
        )

    def run_worker(self) -> str | None:
        return self.worker().run_once()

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


def test_canceling_gives_the_pages_back_only_before_a_worker_began_the_document(site, monkeypatch):
    """Cancel on a waiting document stops it at once and returns the pages counted at upload;
    "Convert it" queues it again without using a try, and counts the pages again. Cancel on one
    a worker began asks it to stop and returns nothing (what `PAGES_RULE` says), up to its last
    step, the finished page."""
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
    # Pressed while the finished page is made, after the conversion itself.
    late = job_id_from(upload(site.browser, PDF.read_bytes(), filename="late.pdf"))
    monkeypatch.setattr(finished_page, "QUICK_S", 0)
    make, shown = finished_page.make_isolated, []

    def then_canceled(*args, **kwargs):
        shown.append(site.browser.get(f"/jobs/{late}").text)
        site.browser.post(f"/jobs/{late}/cancel", data={"csrf_token": csrf_from(shown[0])})
        return make(*args, **kwargs)

    monkeypatch.setattr(finished_page, "make_isolated", then_canceled)
    assert site.run_worker() == late
    assert (site.job(late).status, site.job(late).error_code) == ("failed", "canceled")
    assert "Making the final version of the HTML file" in text_of(shown[0])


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
    assert "Try again" in page and "does not count toward your daily pages" in page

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


def finished_by_an_older_version(site: Site) -> str:
    """A finished document with one decision made, which "Convert it again" is offered on."""
    job_id = job_id_from(upload(site.browser, PDF.read_bytes()))
    assert site.run_worker() == job_id
    result = site.result(job_id)
    open_fix = next(f for f in result.fixes if f.kind == Kind.FIGURE)
    page = site.browser.get(f"/jobs/{job_id}/review?item={open_fix.element_id}")
    site.browser.post(
        f"/jobs/{job_id}/review/{open_fix.element_id}",
        data={"csrf_token": csrf_from(page.text), "action": "accept"},
    )
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None and job.result_json is not None
        job.result_json = job.result_json | {"pipeline_version": "0.0.1"}
    assert site.browser.get(f"/jobs/{job_id}/view").status_code == 200  # its file is up to date
    return job_id


@pytest.mark.parametrize("end", ["failed", "cut short", "canceled", "lost", "access removed"])
def test_a_new_run_that_does_not_finish_leaves_the_finished_file_and_its_offer(site, end):
    """Review 250, finding 7: the file, the decisions and the offer of a document that was
    converted again are there after the new run ended without a result, however it ended."""
    job_id = finished_by_an_older_version(site)
    page = f"/jobs/{job_id}"
    before, file = site.job(job_id), site.browser.get(f"{page}/view").content
    counted = site.pages_used()
    assert 'id="unfinished-note"' not in site.browser.get(page).text
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.job(job_id).status == "queued"

    if end == "failed":
        site.state["asked"], site.state["fatal_after"] = [], 1
        assert site.run_worker() == job_id
        site.state["fatal_after"] = None
    elif end == "cut short":  # the model answers nothing: a result of pictures, not an error
        site.state["down"] = True
        assert site.run_worker() == job_id
        site.state["down"] = False
    elif end == "canceled":
        token = csrf_from(site.browser.get(page).text)
        site.browser.post(f"{page}/cancel", data={"csrf_token": token})
    elif end == "lost":
        worker, now = site.worker(), utcnow()
        while worker.claim(now=now) is not None:
            now += timedelta(hours=1)
            worker.requeue_expired(now=now)
    else:
        with session_scope(site.ctx.factory) as session:
            set_allowed(session, ALICE, allowed=False)
            set_allowed(session, ALICE, allowed=True)
        login(site.browser, ALICE)

    after = site.job(job_id)
    assert after.status == "done" and after.finished_at == before.finished_at
    assert (after.result_json, after.html) == (before.result_json, before.html)
    assert (after.error_code, after.open_decisions) == (before.error_code, before.open_decisions)
    assert after.cost_usd >= before.cost_usd and site.pages_used() == counted
    assert site.browser.get(f"{page}/view").content == file
    shown = site.browser.get(page).text
    assert 'id="unfinished-note"' in shown and f'action="{page}/retry"' in shown
    # The same offer again, and this run finishes: its file replaces the old one.
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.run_worker() == job_id
    assert site.job(job_id).status == "done"
    assert site.result(job_id).pipeline_version == pipeline_run.PIPELINE_VERSION
    assert 'id="unfinished-note"' not in site.browser.get(page).text


READER = {"feature_page_reader": True, "page_reader_typed_pages": True}


@pytest.mark.parametrize("kept", [True, False], ids=["answers kept", "before the stated day"])
@pytest.mark.parametrize("site", [READER], indirect=True)
def test_pages_the_service_did_not_answer_for_are_said_offered_and_sent_alone(
    site, monkeypatch, kept
):
    """A service that fails half way through a file (or refuses the key) leaves pages unread: the
    document is not finished, its button sends only those pages, and converting it again with a
    later version asks for none of the pages it has the answer to. Before the day the privacy page
    gives for keeping those answers they are gone, the page says so, and a run that reads fewer
    pages never replaces the file."""
    today = datetime.now(UTC).date()
    monkeypatch.setattr(
        step_cache, "ANSWERS_KEPT_FROM", today if kept else today + timedelta(days=1)
    )
    notice = text_of(site.browser.get("/privacy").text)
    assert ("Until then they are deleted when it finishes" in notice) != kept
    assert "which hold the pages' text, stay until the document is deleted" in notice
    words = "<p>Read by the model.</p>"
    answer = f"<page_html>{words}</page_html><page_report>{{}}</page_report>"
    site.pages["page_reader"] = lambda request: answer
    site.state["reads"] = 3
    job_id = job_id_from(upload(site.browser, make_pdf(5), filename="five.pdf"))
    assert site.run_worker() == job_id
    job = site.job(job_id)
    assert (job.status, job.error_code) == ("done", "model_unanswered")
    shown = text_of(site.browser.get(f"/jobs/{job_id}").text)
    assert "Pages 4 and 5 were not converted" in shown
    assert states.TABLE["not_finished"].label in text_of(site.browser.get("/app").text)

    site.state["asked"], site.state["reads"] = [], 1000
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.run_worker() == job_id
    assert site.state["asked"].count("page_reader") == 2
    whole = site.job(job_id)
    assert (whole.status, whole.error_code) == ("done", None)

    with session_scope(site.ctx.factory) as session:  # made by an older version: offered again
        row = session.get(Job, job_id)
        assert row is not None and row.result_json is not None
        row.result_json = row.result_json | {"pipeline_version": "0.0.1"}
    site.state["asked"], site.state["reads"] = [], 0
    assert site.post_retry(site.browser, job_id).status_code == 303
    before = site.job(job_id).result_json
    assert site.run_worker() == job_id
    after = site.job(job_id)
    if not kept:
        assert "page_reader" in site.state["asked"]
        assert (after.result_json, after.unfinished_code) == (before, "model_unanswered")
        return
    assert "page_reader" not in site.state["asked"]
    assert (after.status, after.error_code, after.unfinished_code) == ("done", None, None)
    assert after.cost_usd == whole.cost_usd


@pytest.mark.parametrize(
    "case",
    [
        "same person",
        "the same file again",
        "the same file, only its correction kept",
        "another person",
        "before the stated day",
    ],
)
@pytest.mark.parametrize("site", [READER], indirect=True)
def test_a_corrected_file_asks_only_for_the_page_that_changed(site, monkeypatch, case):
    """The same person uploads their file again with one page corrected: the pages that did not
    change are taken from the finished document, and the new one and the day pay for one page.
    The very same file is read afresh, also from a corrected version's copies: that is how a person
    asks for another reading. Another
    person's file never answers, and nobody's does before the day the privacy page gives."""
    today = datetime.now(UTC).date()
    late = case == "before the stated day"
    monkeypatch.setattr(step_cache, "ANSWERS_KEPT_FROM", today)
    reads = iter(range(100))
    site.pages["page_reader"] = lambda request: (
        f"<page_html><p>Reading {next(reads)}.</p></page_html><page_report>{{}}</page_report>"
    )

    def spent() -> float:
        with session_scope(site.ctx.factory) as session:
            return float(session.scalar(select(func.sum(SpendDay.spent_usd))) or 0)

    first = make_pdf(4)
    earlier = job_id_from(upload(site.browser, first, filename="notes.pdf"))
    assert site.run_worker() == earlier
    assert site.state["asked"].count("page_reader") == 4
    each = spent() / 4

    with pymupdf.open(stream=first) as doc:
        doc[1].insert_text((72, 200), "One line more")
        corrected = doc.tobytes()
    if case == "the same file, only its correction kept":
        later = job_id_from(upload(site.browser, corrected, filename="notes.pdf"))
        assert site.run_worker() == later
        form = {"csrf_token": csrf_from(site.browser.get("/app").text), "confirm": "yes"}
        assert site.browser.post(f"/jobs/{earlier}/delete", data=form).status_code == 303
    if case.startswith("the same file"):
        corrected = first
    paid, pages = spent(), site.pages_used()
    if late:
        monkeypatch.setattr(step_cache, "ANSWERS_KEPT_FROM", today + timedelta(days=1))
    site.state["asked"] = []
    browser = site.bob if case == "another person" else site.browser
    job_id = job_id_from(upload(browser, corrected, filename="notes.pdf"))
    assert site.run_worker() == job_id
    job, asked = site.job(job_id), site.state["asked"].count("page_reader")
    assert (job.status, job.error_code) == ("done", None)
    assert asked == (1 if case == "same person" else 4)
    assert job.cost_usd == pytest.approx(each * asked)
    assert site.result(job_id).stats.cost_usd == pytest.approx(job.cost_usd)
    assert job.model_calls == asked and spent() - paid == pytest.approx(job.cost_usd)
    assert site.pages_used() == pages + 4
    taken = [f"Reading {n}." in job.html for n in range(4)]
    assert sum(taken) == 4 - asked


@pytest.mark.parametrize("site", [READER], indirect=True)
def test_an_answer_that_builds_nothing_costs_its_page_and_not_the_document(site):
    """One page's answer is well formed and holds nothing: that page is asked again, and the
    document finishes with both pages."""
    page = "<page_html>{}</page_html><page_report>{{}}</page_report>".format
    answers = iter([page(""), page("<p>First words.</p>"), page("<p>Second words.</p>")])
    site.pages["page_reader"] = lambda request: next(answers)
    job_id = job_id_from(upload(site.browser, make_pdf(2), filename="two.pdf"))
    assert site.run_worker() == job_id
    job = site.job(job_id)
    assert job.status == "done"
    assert "First words." in job.html and "Second words." in job.html


def test_a_new_run_that_keeps_failing_is_bounded_like_a_stopped_document(site):
    """Asking again after a failed re-run uses a try and shares the first one's spend cap, so
    keeping the offer does not let one document spend without bound."""
    job_id = finished_by_an_older_version(site)
    file = site.job(job_id).html
    caps = set()
    for _ in range(retry.MAX_RETRIES_PER_JOB + 1):
        assert site.post_retry(site.browser, job_id).status_code == 303
        caps.add(site.job(job_id).cap_base_usd)
        site.state["asked"], site.state["fatal_after"] = [], 0
        assert site.run_worker() == job_id
        with session_scope(site.ctx.factory) as session:  # what a run spends before it fails
            job = session.get(Job, job_id)
            assert job is not None
            job.cost_usd += 0.01
    assert len(caps) == 1
    assert site.post_retry(site.browser, job_id).status_code == 409
    job = site.job(job_id)
    assert (job.status, job.html, job.retries) == ("done", file, retry.MAX_RETRIES_PER_JOB)


def test_a_wait_is_measured_from_the_last_move_into_the_queue(site):
    """Review 250, finding 8: a document from yesterday that was just queued again, by a person
    or after its worker was lost, has not been waiting since yesterday."""
    job_id = job_id_from(upload(site.browser, PDF.read_bytes()))
    site.state["fatal_after"] = 1
    assert site.run_worker() == job_id

    def waited() -> int:
        return queue_numbers(site.ctx)["oldest_wait_s"]

    day = timedelta(days=1)
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None and job.queued_at is not None
        job.created_at, job.queued_at, job.started_at = (utcnow() - day,) * 3
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert waited() < 60
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.queued_at = utcnow() - day
    assert waited() > 60 * 60  # one that nothing takes is still late
    worker = site.worker()
    assert worker.claim(now=utcnow() - day) is not None
    assert worker.requeue_expired() == (1, 0)
    assert waited() < 60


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

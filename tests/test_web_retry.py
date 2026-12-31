"""T3-1: a stopped or partly converted document is tried again without paying twice.

The real pipeline runs here, with the offline model client made to fail on demand: a run
that stops half way keeps its answers, "Try again" asks the model only for the rest,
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
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import DocumentResult, ModelCall
from readablestem.models import make_vision_client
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

PDF = make_pdf(4)


class Flaky:
    """The offline client, except that it can stop answering: for every request
    (`down`), after `reads` whole pages, for the steps in `lost`, or by raising a
    configuration error after `fatal_after` requests (a run that dies half way)."""

    def __init__(self, inner, state: dict) -> None:
        self._inner = inner
        self._state = state

    def run_text(self, request, **kwargs):
        state = self._state
        state["asked"].append(request.step)
        if state["fatal_after"] is not None and len(state["asked"]) > state["fatal_after"]:
            raise ConfigError("the model is not set up")
        lost = state["down"] or request.step in state["lost"]
        if lost or state["asked"].count(request.step) > state["reads"]:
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
        self.state: dict = {"down": False, "fatal_after": None, "asked": [], "reads": 1000}
        self.state["lost"] = set()
        self.pages: dict = {}  # what the offline client answers for a page, when not its own
        values = {"max_pages_per_job": 30, "model_concurrency": 1}
        values |= settings
        self.settings = make_settings(tmp_path, **values)
        self.app = create_app(self.settings, client_factory=self.make_client)
        self.ctx = self.app.state.ctx

    def make_client(self, settings, budget):
        offline = make_vision_client(settings, budget, fake=True)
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
def site(tmp_path, request, monkeypatch):
    # Before the day the privacy page gives, a finished document keeps no answers.
    monkeypatch.setattr(
        step_cache, "ANSWERS_KEPT_FROM", datetime.now(UTC).date() + timedelta(days=1)
    )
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


def baseline(site: Site) -> tuple[DocumentResult, int, float]:
    """A clean run of the same file on the same site: its result, the model requests it
    made and what it cost."""
    site.state["asked"] = []
    job_id = job_id_from(upload(site.browser, PDF, filename="clean.pdf"))
    assert site.run_worker() == job_id
    return site.result(job_id), len(site.state["asked"]), site.job(job_id).cost_usd


def fixes_json(result: DocumentResult) -> list[dict]:
    return [f.model_dump(mode="json") for f in result.fixes]


# --------------------------------------------------------------------------- cancel


def test_canceling_gives_the_pages_back_only_before_a_worker_began_the_document(site, monkeypatch):
    """Cancel on a waiting document stops it at once and returns the pages counted at upload;
    "Convert it" queues it again without using a try, counts the pages again and says so, but
    only when the cancel had returned them. Cancel on one
    a worker began asks it to stop and returns nothing (what `pages_rule` says), up to its last
    step, the finished page."""
    job_id = job_id_from(upload(site.browser, PDF, filename="waiting.pdf"))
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
    assert "nothing was counted" not in text_of(site.browser.get(page).text)
    # Canceled again after midnight: the upload's day is over, so nothing comes back, and
    # converting it once more does not count the same pages twice.
    with session_scope(site.ctx.factory) as session:
        row, day = session.get(Job, job_id), session.scalar(select(QuotaDay))
        assert row is not None and day is not None
        row.created_at -= timedelta(days=1)
        day.day -= timedelta(days=1)
    site.browser.post(f"{page}/cancel", data={"csrf_token": csrf_from(site.browser.get(page).text)})
    assert site.pages_used() == counted
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.pages_used() == counted
    assert "nothing was counted" in text_of(site.browser.get(page).text)
    assert site.run_worker() == job_id and site.job(job_id).status == "done"
    # Not an upload of someone else's: only the owner may cancel.
    other = site.bob.post(
        f"{page}/cancel", data={"csrf_token": csrf_from(site.bob.get("/app").text)}
    )
    assert other.status_code == 404
    # One a worker began is asked to stop; its pages stay counted.
    begun = job_id_from(upload(site.browser, PDF, filename="begun.pdf"))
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
    late = job_id_from(upload(site.browser, PDF, filename="late.pdf"))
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


def run_with(site: Site, kept: dict) -> DocumentResult:
    """One conversion that is given the answers `kept` holds and adds its own to them."""

    before = dict(kept)

    class Cache:
        def answer(self, key: str) -> dict | None:
            return before.get(key)

        def keep(self, key: str, row: dict) -> None:
            kept[key] = row

    budget = JobBudget(InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=500)
    site.state["asked"] = []
    return pipeline_run.convert_pdf(
        PDF,
        settings=site.settings,
        client=site.make_client(site.settings, budget),
        concurrency=1,
        step_cache=Cache(),
    ).result


def test_a_second_run_of_the_same_file_asks_the_model_nothing(site):
    kept: dict = {}
    first = run_with(site, kept)
    assert site.state["asked"]
    second = run_with(site, kept)
    assert site.state["asked"] == [] and fixes_json(second) == fixes_json(first)


# --------------------------------------------------------------------------- a run that dies


def test_a_run_that_dies_half_way_pays_only_for_what_it_had_no_answer_to(site):
    clean, clean_requests, clean_cost = baseline(site)
    assert clean_requests == 4
    used_before = site.pages_used()

    site.state["asked"] = []
    site.state["fatal_after"] = 2  # the third request finds the model not set up
    job_id = job_id_from(upload(site.browser, PDF, filename="worked.pdf"))
    assert site.run_worker() == job_id
    job = site.job(job_id)
    assert (job.status, job.error_code) == ("failed", "model_not_configured")
    assert site.records(job_id) == 2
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
    # The two tries together asked and paid what one clean run does, for the same document.
    assert len(site.state["asked"]) == clean_requests - 2
    assert again.cost_usd == pytest.approx(clean_cost)
    assert site.pages_used() == used_after_upload
    assert fixes_json(site.result(job_id)) == fixes_json(clean)
    # A finished job that nothing can improve keeps no records.
    assert site.records(job_id) == 0


def test_converting_again_on_a_newer_release_pays_for_no_answer_twice(site, monkeypatch):
    monkeypatch.setattr(step_cache, "ANSWERS_KEPT_FROM", datetime.now(UTC).date())
    job_id = finished_by_an_older_version(site)
    before = site.job(job_id)
    site.state["asked"] = []
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.run_worker() == job_id
    after = site.job(job_id)
    assert site.result(job_id).pipeline_version == pipeline_run.PIPELINE_VERSION
    assert site.state["asked"] == []
    assert (after.cost_usd, after.model_calls) == (before.cost_usd, before.model_calls)


def test_the_steps_kept_are_deleted_with_the_job(site):
    site.state["fatal_after"] = 2
    job_id = job_id_from(upload(site.browser, PDF))
    site.run_worker()
    assert site.records(job_id) > 0
    token = csrf_from(site.browser.get(f"/jobs/{job_id}").text)
    site.browser.post(f"/jobs/{job_id}/delete", data={"csrf_token": token, "confirm": "yes"})
    assert site.records(job_id) == 0


# --------------------------------------------------------------------------- the limits


def test_a_job_can_be_tried_again_only_a_few_times(site):
    site.state["fatal_after"] = 1
    job_id = job_id_from(upload(site.browser, PDF))
    site.run_worker()
    assert site.job(job_id).status == "failed"
    with session_scope(site.ctx.factory) as session:  # one try short of the cap
        job = session.get(Job, job_id)
        assert job is not None
        job.retries = retry.MAX_RETRIES_PER_JOB - 1
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.job(job_id).retries == retry.MAX_RETRIES_PER_JOB
    site.run_worker()
    assert site.job(job_id).status == "failed"
    refused = site.post_retry(site.browser, job_id)
    assert refused.status_code == 409 and "No more tries" in refused.text
    # A stop for the day's money, the site's or the account's own share of it, is not a failure:
    # a long file goes on the next day, on as many days as it needs.
    for code in ("budget_daily_share", "budget_daily", "budget_daily_share"):
        with session_scope(site.ctx.factory) as session:
            job = session.get(Job, job_id)
            assert job is not None
            job.status, job.error_code = "failed", code
        assert "No more tries" not in site.browser.get(f"/jobs/{job_id}").text
        assert site.post_retry(site.browser, job_id).status_code == 303
        assert site.job(job_id).retries == retry.MAX_RETRIES_PER_JOB


def finished_by_an_older_version(site: Site) -> str:
    """A finished document with one decision made, which "Convert it again" is offered on."""
    page = '<p>Kinematics <mark class="unsure" data-alt="page|pace">page</mark></p>'
    site.pages["page_reader"] = lambda request: (
        f"<page_html>{page}</page_html><page_report>{{}}</page_report>"
    )
    job_id = job_id_from(upload(site.browser, PDF))
    assert site.run_worker() == job_id
    result = site.result(job_id)
    open_fix = next(f for f in result.fixes if f.review == "required")
    shown = site.browser.get(f"/jobs/{job_id}/review?item={open_fix.element_id}")
    site.browser.post(
        f"/jobs/{job_id}/review/{open_fix.element_id}",
        data={"csrf_token": csrf_from(shown.text), "action": "accept"},
    )
    with session_scope(site.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None and job.result_json is not None
        job.result_json = job.result_json | {"pipeline_version": "0.0.1"}
    assert site.browser.get(f"/jobs/{job_id}/record").status_code == 200  # its file is up to date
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


@pytest.mark.parametrize("kept", [True, False], ids=["answers kept", "before the stated day"])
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

    # A change made on a page before it was read: the page now reads differently, and says so.
    unread = next(e for e in site.result(job_id).elements if e.page == 3)
    review = site.browser.get(f"/jobs/{job_id}/review").text
    held = re.search(r'name="version" value="([^"]+)"', review)
    assert held is not None
    change = {
        "action": "heading",
        "level": "2",
        "version": held[1],
        "csrf_token": csrf_from(review),
    }
    edited = site.browser.post(f"/jobs/{job_id}/edit/{unread.id}", data=change)
    assert edited.status_code == 303
    words = f"<p>{unread.text}, read by the model.</p>"
    answer = f"<page_html>{words}</page_html><page_report>{{}}</page_report>"
    site.state["asked"], site.state["reads"] = [], 1000
    assert site.post_retry(site.browser, job_id).status_code == 303
    assert site.run_worker() == job_id
    assert "Page 4: " in text_of(site.browser.get(f"/jobs/{job_id}").text)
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


@pytest.mark.parametrize("site", [{"feature_second_look": True}], indirect=True)
def test_checks_the_service_did_not_answer_are_said_and_the_file_is_whole(site):
    """The service answers for every page, but not for the second look or the closer look at a
    figure. The page, the record and its CSV say what did not run and what to do; the file can be
    downloaded and nothing is offered. A figure a person decided about is no longer named."""
    figure = (
        '<figure data-role="diagram" data-src="box:40,60,300,260">'
        '<p class="summary">A block on a slope.</p></figure>'
    )
    site.pages["page_reader"] = lambda r: (
        f"<page_html><p>The block slides down the slope to the wall.</p>{figure}</page_html>"
    )
    site.state["lost"] = {"second_look", "page_reader_figure"}
    job_id = job_id_from(upload(site.browser, make_pdf(1), filename="figure.pdf"))
    page = f"/jobs/{job_id}"
    assert site.run_worker() == job_id
    shown = site.browser.get(page).text
    said = "the last check of page 1 and a closer look at 1 figure did not run. Compare these"
    for text in (shown, *(site.browser.get(page + at).text for at in ("/record", "/record.csv"))):
        assert said in text_of(text)
    assert 'id="retry-form"' not in shown
    assert states.state_of(states.Facts.of(site.job(job_id))).key in states.READY_KEYS
    assert site.browser.get(f"{page}/download").status_code == 200

    (fix,) = (f for f in site.result(job_id).fixes if f.figure is not None)
    review = site.browser.get(f"{page}/review?item={fix.element_id}").text
    held = re.search(r'name="version" value="([^"]+)"', review)
    assert held is not None
    data = {"action": "accept", "version": held[1], "csrf_token": csrf_from(review)}
    done = site.browser.post(f"{page}/review/{fix.element_id}", data=data)
    assert done.status_code == 303
    shown = text_of(site.browser.get(page).text)
    assert "the last check of page 1 did not run. Compare this page with the original" in shown
    # What it links to has the converted page beside the PDF, with nothing left to answer too.
    link = re.search(r'<a href="([^"]+)">Compare this page', site.browser.get(page).text)
    assert link is not None
    opened = text_of(site.browser.get(unescape(link[1])).text)
    assert "The block slides down the slope" in opened and "Your PDF, page 1" in opened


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
    job_id = job_id_from(upload(site.browser, PDF))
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
        job_id = job_id_from(upload(browser, PDF))
        token = csrf_from(browser.get(f"/jobs/{job_id}").text)
        rule = site.ctx.limiter.rules["retry_user"]
        answers = [
            browser.post(f"/jobs/{job_id}/retry", data={"csrf_token": token}).status_code
            for _ in range(rule.limit + 1)
        ]
        assert answers[-1] == 429 and 429 not in answers[: rule.limit]


def test_a_person_with_a_full_queue_cannot_add_to_it_by_trying_again(site, monkeypatch):
    from readablestem.web import access

    monkeypatch.setattr(access, "INVITED_FILES_PER_UPLOAD", 1)  # a smaller queue to fill

    site.state["fatal_after"] = 1
    stopped = job_id_from(upload(site.browser, PDF))
    site.run_worker()
    site.state["fatal_after"] = None
    upload(site.browser, PDF, filename="waiting.pdf")
    refused = site.post_retry(site.browser, stopped)
    assert refused.status_code == 429 and "Too many documents in progress" in refused.text
    assert site.job(stopped).status == "failed" and site.job(stopped).retries == 0

"""Live progress by stage: the events `convert_pdf` sends, and how the worker stores them.

Layout and the steps are fakes (as in test_content_run.py); the worker tests use the web
test app with a converter that sends events like the real one.
"""

from __future__ import annotations

import pymupdf
import pytest
from sqlalchemy import select

from fixtures.web.support import ALICE, WebEnv, job_id_from, login, make_pdf, upload
from readablestem.core.types import ProgressEvent
from readablestem.models.fake import FakeVisionClient
from readablestem.web import job_page
from readablestem.web import worker as worker_module
from readablestem.web.db import Job, JobStatus, session_scope
from readablestem.web.worker import JobCancelled


def png() -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    pixmap.set_rect(pixmap.irect, (30, 30, 30))
    return pixmap.tobytes("png")


# --------------------------------------------------------------------------- the worker


class StageConverter:
    """A fake `convert_pdf` that sends the events the real one sends (see above) and
    can stop part way, to look at the job row while it runs."""

    def __init__(self, env: WebEnv, events: list[ProgressEvent], pause_after: int | None = None):
        self.env = env
        self.events = events
        self.pause_after = pause_after
        self.seen: list[dict | None] = []

    def __call__(self, pdf, /, *, settings, client, progress=None, options=None,
                 stage_progress=None):  # fmt: skip
        assert stage_progress is not None
        for number, event in enumerate(self.events, start=1):
            stage_progress(event)
            if number == self.pause_after:
                self.seen.append(self.progress())
        return self.env.converter.output.model_copy(deep=True)

    def progress(self) -> dict | None:
        with session_scope(self.env.ctx.factory) as session:
            job = session.scalars(select(Job).where(Job.status == JobStatus.RUNNING)).first()
            return None if job is None else job.progress_json


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def run_with(web, converter, **kwargs) -> str:
    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    worker = worker_module.Worker(
        web.settings, web.ctx.factory, converter=converter,
        client_factory=lambda s, b: FakeVisionClient(budget=b), **kwargs,
    )  # fmt: skip
    assert worker.run_once() == job_id
    return job_id


EVENTS = [
    ProgressEvent(stage="layout"),
    ProgressEvent(stage="layout", done=1, total=1, counts={"equation": 3, "figure": 1}),
    ProgressEvent(stage="equations", done=0, total=3),
    ProgressEvent(stage="figures", done=0, total=1),
    ProgressEvent(stage="equations", done=1, total=3),
    ProgressEvent(stage="figures", done=1, total=1),
    ProgressEvent(stage="equations", done=2, total=3),
]


def test_a_cancelled_job_stops_at_its_next_event(web):
    """Deleting the job while it converts: the next event raises, the run stops."""
    deleted: list[bool] = []

    class Deleting(StageConverter):
        def __call__(self, pdf, /, **kw):
            stage_progress = kw["stage_progress"]
            stage_progress(EVENTS[0])
            with session_scope(web.ctx.factory) as session:
                session.query(Job).delete()
            try:
                for event in EVENTS[1:]:
                    stage_progress(event)
            except JobCancelled:
                deleted.append(True)
                raise
            return web.converter.output.model_copy(deep=True)

    job_id = job_id_from(upload(web.browser, make_pdf(1)))
    worker = worker_module.Worker(
        web.settings, web.ctx.factory, converter=Deleting(web, EVENTS),
        client_factory=lambda s, b: FakeVisionClient(budget=b),
    )  # fmt: skip
    assert worker.run_once() == job_id
    assert deleted == [True]


def test_a_failing_progress_write_never_fails_the_conversion(web, monkeypatch, caplog):
    def broken(self, attempt, value):
        raise RuntimeError("database gone")

    monkeypatch.setattr(worker_module.Worker, "_write_progress", broken)
    job_id = run_with(web, StageConverter(web, EVENTS))
    assert web.job(job_id).status == JobStatus.DONE


# --------------------------------------------------------------------------- the page


def test_a_step_is_always_in_progress_until_the_document_is_ready():
    """The events of a long typed document in the order `convert_pdf` sends them. After the last
    page is read, and again after the last item is, up to a minute passes without an event."""
    layout = {"done": 99, "total": 100}  # (the table search says a page as it starts on it)
    pages = {"done": 100, "total": 100}
    found = {"done": 100, "total": 100, "counts": {"equation": 4, "figure": 3}}
    some, equations = {"done": 1, "total": 4}, {"done": 4, "total": 4}
    figures = {"done": 1, "total": 1}  # two of the three are pages kept as they are
    finished = {"layout": found, "pages": pages, "equations": equations, "figures": figures}
    steps = [
        ({"layout": {}}, "layout"),
        ({"layout": layout}, "layout"),
        ({"layout": layout, "pages": {"done": 1, "total": 100}}, "pages"),
        ({"layout": layout, "pages": pages}, "join"),
        ({"layout": found, "pages": pages, "equations": some, "figures": figures}, "equations"),
        (finished, "assemble"),
        (finished | {"assemble": {}}, "assemble"),
        (finished | {"assemble": {}, "compare": {"done": 2, "total": 2}}, "compare"),
        (finished | {"assemble": {}, "checks": {}}, "checks"),
        (finished | {"assemble": {}, "checks": {}, "finish": {}}, "finish"),
        ({"layout": found}, "assemble"),  # nothing found that a model step reads
    ]
    for stages, stage in steps:
        progress = {"stages": stages}
        assert job_page.current_stage(progress) == stage
        assert stage in job_page.STAGE_SENTENCES
        lines = job_page.stage_lines(progress)
        assert [line.state for line in lines].count("now") == 1, (stage, lines)
        assert lines[-1].state == "now" or stage == "equations"


def test_what_was_found_and_the_steps_that_count_it_say_the_same_number():
    """The layout counts every figure; the figures step leaves out a page kept as its picture."""
    found = {"done": 9, "total": 9, "counts": {"equation": 10, "figure": 3}}
    stages = {"layout": found, "equations": {"done": 6, "total": 10}}
    stages["figures"] = {"done": 0, "total": 1}
    lines = [line.text for line in job_page.stage_lines({"stages": stages})]
    assert "Found 10 equations and 1 figure" in lines

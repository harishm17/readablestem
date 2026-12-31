"""Shared helpers for the web tests (tests/test_web_*.py).

Imported as `fixtures.web.support` (pytest puts tests/ on sys.path). Everything is
offline: SQLite in tmp_path, a fake converter that returns a fixed `ConversionOutput`,
`FakeVisionClient`, PDFs generated with PyMuPDF, and dev login.

The fake document deliberately contains SECRET-* markers in every kind of content
(text, LaTeX, alt text, filename) so tests can assert none of it reaches the logs.
"""

from __future__ import annotations

import base64
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import jinja2
import pymupdf
from fastapi.testclient import TestClient
from sqlalchemy import event, update
from sqlalchemy.engine import Engine

from readablestem.config import Settings
from readablestem.core import structure_move
from readablestem.core.budget import JobBudget
from readablestem.core.types import (
    Check,
    ConversionOutput,
    DocumentResult,
    DocumentStats,
    Element,
    EquationFix,
    FigureFix,
    Fix,
    HeadingFix,
    Kind,
    ModelCall,
    Status,
    TagFacts,
)
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline.assemble import RENDER_META, RENDER_VERSION
from readablestem.pipeline.speech import SPEECH_VERSION
from readablestem.web import uploads
from readablestem.web.app import create_app
from readablestem.web.auth import set_allowed
from readablestem.web.db import LARGE_COLUMNS, Job, JobStatus, session_scope
from readablestem.web.routes import uploads as upload_routes
from readablestem.web.worker import Worker

SECRETS = (
    "SECRET-DOC-TEXT",
    "SECRET-HEADING",
    "SECRETLATEX",
    "SECRET-ALT",
    "SECRET-FILENAME",
    "SECRET-CAPTION",
)
ADMIN = "admin@example.org"
ALICE = "alice@example.org"
BOB = "bob@example.org"

# 1x1 transparent PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
_CSRF = re.compile(r'name="csrf_token" value="([^"]+)"')


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "test",
        "database_url": f"sqlite:///{tmp_path}/web.db",
        "dev_login_enabled": True,
        "admin_emails": ADMIN,
        "run_worker": False,
        "contact_email": "help@example.org",
        "per_user_daily_page_quota": 20,
        "daily_spend_cap_usd": 5.0,
        "max_pages_per_job": 5,
        "max_upload_mb": 1,
        # No keeping of larger files for choosing their pages (web/pending.py) unless a test
        # asks for it: the limits above are then what a file is refused at.
        "max_large_upload_mb": 1,
        "max_source_pages": 5,
        "google_client_id": None,
        "google_client_secret": None,
        "session_secret": None,
        # Word and PowerPoint uploads depend on LibreOffice being installed; the tests that
        # are about them (tests/test_web_office.py) turn this on.
        "office_input_enabled": False,
        # The sandbox probe is run by the tests that are about it (tests/test_sandbox_status.py).
        "sandbox_probe_at_startup": False,
    }
    values.update(overrides)
    if values["env"] != "prod":
        # Browser tests share one server and one address for many sign-ins and uploads; the
        # rate limit tests (tests/test_audit_ratelimit.py) switch it back on. Production
        # settings keep the default, which production requires.
        values.setdefault("rate_limits_enabled", False)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def make_pdf(pages: int = 1, text: str = "Kinematics") -> bytes:
    doc = pymupdf.open()
    for number in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"{text} page {number + 1}")
    data = doc.tobytes()
    doc.close()
    _PLAIN[data] = (pages, text)
    return data


# Each `make_pdf()` file by what it was made from, and what the upload check said of the first
# one made so.
_PLAIN: dict[bytes, tuple[int, str]] = {}
_CHECKED: dict[tuple, tuple] = {}


def _inspect_upload(data: bytes, **asked: Any) -> tuple:
    """`uploads.inspect_upload`, which starts two confined children for every upload. A plain
    `make_pdf()` file goes through them once in a run. A later one made and asked about alike
    gets the same counts, and its moved bytes from the function the child calls, in this
    process. Every other file goes through the children each time."""
    made = _PLAIN.get(data)
    if made is None:
        return uploads.inspect_upload(data, **asked)
    key = (made, *sorted(asked.items()))
    if key not in _CHECKED:
        pages, found, moved = uploads.inspect_upload(data, **asked)
        _CHECKED[key] = (pages, found)
        return pages, found, moved
    return (*_CHECKED[key], structure_move.move(data, limit=asked.get("max_bytes")))


upload_routes.inspect_upload = _inspect_upload


def encrypted_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "locked")
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="user", owner_pw="own")
    doc.close()
    return data


def fake_result() -> DocumentResult:
    """A small finished document: a heading, a paragraph, two equations, a figure."""
    call = ModelCall(step="equation", model="gpt-6.1-sol", prompt_version="eq-test", cost_usd=0.004)
    elements = [
        Element(id="p1-e0", kind=Kind.HEADING, page=0, bbox=(0, 0, 1, 1), order=0,
                text="SECRET-HEADING Kinematics", font_size=18, bold=True),
        Element(id="p1-e1", kind=Kind.PARAGRAPH, page=0, bbox=(0, 1, 1, 2), order=1,
                text="SECRET-DOC-TEXT The speed is ⟦p1-e2⟧."),
        Element(id="p1-e2", kind=Kind.EQUATION, page=0, bbox=(0, 1, 1, 2), order=2,
                display="inline", parent_id="p1-e1"),
        Element(id="p1-e3", kind=Kind.EQUATION, page=0, bbox=(0, 2, 1, 3), order=3,
                display="block"),
        Element(id="p1-e4", kind=Kind.FIGURE, page=0, bbox=(0, 3, 1, 4), order=4,
                caption="Figure 1 SECRET-CAPTION"),
        Element(id="p1-e5", kind=Kind.EQUATION, page=0, bbox=(0, 4, 1, 5), order=5,
                display="block"),
    ]  # fmt: skip
    fixes = [
        Fix(element_id="p1-e0", kind=Kind.HEADING, status=Status.ACCEPTED, confidence=1.0,
            heading=HeadingFix(level=1, text="SECRET-HEADING Kinematics")),
        Fix(element_id="p1-e2", kind=Kind.EQUATION, status=Status.ACCEPTED, confidence=0.97,
            equation=EquationFix(latex="v = d / t", mathml="<math><mi>v</mi><mo>=</mo>"
                                 "<mi>d</mi><mo>/</mo><mi>t</mi></math>",
                                 speech="v equals d over t", display="inline",
                                 speech_version=SPEECH_VERSION),
            checks=[Check(name="latex.allowed_commands", passed=True)], calls=[call]),
        Fix(element_id="p1-e3", kind=Kind.EQUATION, status=Status.NEEDS_REVIEW, confidence=0.55,
            equation=EquationFix(latex=r"\SECRETLATEX{x}", mathml="<math display=\"block\">"
                                 "<mi>x</mi><mo>+</mo><mn>1</mn></math>",
                                 speech="x plus 1", display="block",
                                 speech_version=SPEECH_VERSION),
            checks=[Check(name="latex.allowed_commands", passed=False, severity="warning",
                          code="unknown_command")], calls=[call]),
        Fix(element_id="p1-e4", kind=Kind.FIGURE, status=Status.NEEDS_REVIEW, confidence=0.6,
            figure=FigureFix(figure_type="chart", alt="SECRET-ALT a rising line"),
            calls=[call]),
        Fix(element_id="p1-e5", kind=Kind.EQUATION, status=Status.ABSTAINED, confidence=0.2,
            reason="low_confidence"),
    ]  # fmt: skip
    return DocumentResult(
        pipeline_version="test",
        prompt_versions={"equation": "eq-test"},
        title="SECRET-HEADING Kinematics",
        elements=elements,
        fixes=fixes,
        stats=DocumentStats(
            pages=1,
            cost_usd=0.012,
            latency_ms=5,
            model_calls=3,
            by_kind={"equation": 3, "figure": 1, "heading": 1},
            by_status={"accepted": 2, "needs_review": 2, "abstained": 1},
        ),
        html=as_current(
            "<!doctype html><html lang='en'><head><title>SECRET-HEADING</title></head><body>"
            "<main><h1>SECRET-HEADING Kinematics</h1><p>SECRET-DOC-TEXT</p></main></body></html>"
        ),
    )


def as_current(html: str) -> str:
    """Hand-written HTML marked as made by the current renderer, so the app serves it as
    stored instead of making the page again from the stored result
    (`routes.files.current_file`)."""
    line = f'<meta name="{RENDER_META}" content="{RENDER_VERSION}">'
    if "<head>" in html:
        return html.replace("<head>", "<head>" + line, 1)
    return re.sub(r"(<html\b[^>]*>)", lambda m: m.group(1) + line, html, count=1)


def fake_output() -> ConversionOutput:
    return ConversionOutput(result=fake_result(), crops={"p1-e3": PNG, "p1-e4": PNG, "p1-e5": PNG})


def output_with_nul() -> ConversionOutput:
    """`fake_output()` with NUL characters (they occur in text extracted from PDFs) in the
    HTML, an element's text and an alt text. Postgres refuses NUL in text and JSON."""
    output = fake_output()
    result = output.result
    result.html = result.html.replace("SECRET-DOC-TEXT", "SECRET-DOC-TEXT\x00tail")
    result.elements[1].text = "para\x00graph"
    assert result.fixes[3].figure is not None
    result.fixes[3].figure.alt = "alt\x00text"
    return output


class FakeConverter:
    """Stands in for `pipeline.run.convert_pdf`; records calls, can raise instead."""

    def __init__(self, output: ConversionOutput | None = None) -> None:
        self.output = output or fake_output()
        self.calls: list[dict[str, Any]] = []
        self.raises: BaseException | None = None
        self.before_return: Callable[[], None] | None = None
        self.tags: TagFacts | None = None  # what it tells the tag observer, before anything else

    def __call__(
        self,
        pdf_bytes: bytes,
        /,
        *,
        settings,
        client,
        progress=None,
        options=None,
        stage_progress=None,
        concurrency=None,
        tag_observer=None,
    ) -> ConversionOutput:
        if tag_observer is not None and self.tags is not None:
            tag_observer(self.tags)
        self.calls.append(
            {
                "pdf": pdf_bytes,
                "settings": settings,
                "client": client,
                "options": options,
                "concurrency": concurrency,
            }
        )
        if progress is not None:
            progress(1, 1)
        if self.raises is not None:
            raise self.raises
        if self.before_return is not None:
            self.before_return()
        return self.output.model_copy(deep=True)


def fake_client_factory(settings: Settings, budget: JobBudget) -> FakeVisionClient:
    return FakeVisionClient(budget=budget)


def with_file(env: Any, job_id: str | None = None) -> Job:
    """The job after its HTML file is up to date: a review write only marks the file out
    of date, and the review record, which lists the file's checks, has it made
    (`routes.files.current_file`). A draft's page is not that file."""
    job_id = job_id or env.job_id
    response = env.browser.get(f"/jobs/{job_id}/record")
    assert response.status_code == 200, response.status_code
    return env.job(job_id)


def csrf_from(html: str) -> str:
    match = _CSRF.search(html)
    assert match, "no CSRF token in page"
    return match.group(1)


# Compiled templates, kept between tests and runs: each test builds its own app, and without
# this each app compiles every template again. Keyed by a template's path and the hash of its
# source, so an edited template is compiled again.
COMPILED_TEMPLATES = jinja2.FileSystemBytecodeCache()


@event.listens_for(Engine, "connect")
def _no_disk_sync(connection: Any, _record: Any) -> None:
    """A test database need not survive a power cut, so SQLite does not wait for the disk."""
    if isinstance(connection, sqlite3.Connection):
        connection.execute("PRAGMA synchronous=OFF")


class WebEnv:
    """One app + database for a test, plus helpers to drive it like a browser."""

    def __init__(self, tmp_path: Path, **overrides: Any) -> None:
        self.settings = make_settings(tmp_path, **overrides)
        self.converter = FakeConverter()
        self.app = create_app(
            self.settings, converter=self.converter, client_factory=fake_client_factory
        )
        self.ctx = self.app.state.ctx
        self.ctx.templates.env.bytecode_cache = COMPILED_TEMPLATES
        if self.settings.feature_latex_source or self.settings.feature_word_source:
            self.ctx.sandbox.set("pass")  # as if the probe had passed on this machine

    @contextmanager
    def running(self) -> Iterator[TestClient]:
        with TestClient(self.app, follow_redirects=False) as client:
            yield client

    def client(self) -> TestClient:
        """Another browser (own cookies) on the already-started app."""
        return TestClient(self.app, follow_redirects=False)

    def allow(self, email: str, *, admin: bool = False) -> None:
        with session_scope(self.ctx.factory) as session:
            set_allowed(session, email, allowed=True, admin=admin)

    def worker(self, **kwargs: Any) -> Worker:
        kwargs.setdefault("free_memory", lambda: 10**12)  # whatever this machine has left
        return Worker(
            self.settings,
            self.ctx.factory,
            converter=self.converter,
            client_factory=fake_client_factory,
            sandbox=self.ctx.sandbox,
            **kwargs,
        )

    def finish(self, job_id: str) -> None:
        """A claimed job is done, without converting it."""
        with session_scope(self.ctx.factory) as session:
            session.execute(update(Job).where(Job.id == job_id).values(status=JobStatus.DONE))

    def run_worker(self) -> str | None:
        return self.worker().run_once()

    def job(self, job_id: str) -> Job:
        with session_scope(self.ctx.factory) as session:
            job = session.get(Job, job_id, options=LARGE_COLUMNS)
            assert job is not None
            return job


def login(client: TestClient, email: str):
    token = csrf_from(client.get("/dev-login").text)
    return client.post("/dev-login", data={"csrf_token": token, "email": email})


def cookie_payload(client: TestClient) -> str:
    """The text inside the signed session cookie (it is readable by its owner)."""
    value = next(iter(client.cookies.jar)).value
    assert value
    body = value.split(".")[0]
    return base64.b64decode(body + "=" * (-len(body) % 4)).decode("utf-8", "replace")


def token(client: TestClient, path: str = "/app") -> str:
    return csrf_from(client.get(path).text)


def upload(
    client: TestClient,
    data: bytes,
    *,
    filename: str = "notes.pdf",
    keep: bool = False,
    share: bool = False,
    exam: bool = False,
    language: str | None = None,
    csrf: str | None = None,
):
    fields = {"csrf_token": csrf if csrf is not None else token(client)}
    if language:
        fields["language"] = language
    if keep:
        fields["keep"] = "on"
    if share:
        fields["share"] = "on"
    if exam:
        fields["exam"] = "on"
    return client.post("/jobs", data=fields, files={"pdf": (filename, data, "application/pdf")})


def statement_values(ctx: Any) -> str:
    """Every value the compiled statements in the database engine's cache hold."""
    engine: Engine = ctx.factory.kw["bind"]
    cache = engine.get_execution_options().get("compiled_cache", engine._compiled_cache)
    kept = list(cache.values())
    assert kept  # it is the cache in use
    return str([bind.value for statement in kept for bind in statement.binds.values()])


def fetch(client: TestClient, path: str):
    """GET a download as a person does: a draft is sent to its draft page first, and
    "Download the draft anyway" (a POST with the CSRF token) leads on to the file."""
    response = client.get(path)
    location = response.headers.get("location", "")
    if response.status_code != 303 or "/draft" not in location:
        return response
    page = client.get(location)
    if page.status_code != 200:
        return page
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page.text))
    confirmed = client.post(location.split("?")[0], data=fields)
    assert confirmed.status_code == 303, confirmed.text
    return client.get(confirmed.headers["location"])


def job_id_from(response) -> str:
    location = response.headers["location"]
    assert location.startswith("/jobs/"), location
    return location.rsplit("/", 1)[-1]

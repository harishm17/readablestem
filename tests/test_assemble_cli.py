"""`readablestem convert`: happy path with --fake, spend flags, and error exits (offline)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from latex2mathml.converter import convert

from readablestem import models
from readablestem.cli import convert as convert_cli
from readablestem.cli.main import build_parser, main
from readablestem.config import ConfigError, Settings
from readablestem.core.types import (
    Check,
    Element,
    EquationFix,
    Fix,
    HeadingFix,
    Kind,
    Status,
)
from readablestem.models.base import VisionRequest
from readablestem.models.fake import FakeVisionClient
from readablestem.models.pricing import UnknownModelError
from readablestem.pipeline import equation_step, figure_step, heading_step, html_checks, layout
from readablestem.pipeline.layout import Layout, LayoutError

TITLE = "Private lecture notes on kinematics"
PARAGRAPH = "Confidential paragraph text from the instructor."
TEST_KEY = "sk-test-not-a-real-key"


def cli_settings(**kw: Any) -> Settings:
    """Settings for a CLI run: no .env, a dummy API key unless the test says otherwise."""
    kw.setdefault("openai_api_key", TEST_KEY)
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


class LazyKeyClient:
    """Shaped like WP1's OpenAIVisionClient: construction never needs a key; the first
    `run()` reads it (`settings.require_openai_key()`) and raises ConfigError."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.runs = 0

    def run(self, request, schema, *, is_fallback=False):
        self.runs += 1
        self.settings.require_openai_key()
        raise AssertionError("a real request was attempted")


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    for n in range(2):
        doc.new_page().insert_text((72, 72), f"Page {n + 1}")
    path = tmp_path / "notes.pdf"
    doc.save(path)
    doc.close()
    return path


class Pipeline:
    """Fake layout and steps; the equation step calls whatever client the CLI built."""

    def __init__(self) -> None:
        self.analyze_pages: list[int] | None = None
        self.max_calls_seen: int | None = None

    def analyze(self, pdf_bytes, *, pages=None, max_pages=None) -> Layout:
        self.analyze_pages = pages
        page = (pages or [0])[0]
        box = (72.0, 72.0, 200.0, 90.0)
        elements = [
            Element(id="p1-e0", kind=Kind.HEADING, page=page, bbox=box, order=0, text=TITLE),
            Element(id="p1-e1", kind=Kind.PARAGRAPH, page=page, bbox=box, order=1, text=PARAGRAPH),
            Element(id="p1-e2", kind=Kind.EQUATION, page=page, bbox=box, order=2, display="block"),
            Element(id="p1-e3", kind=Kind.EQUATION, page=page, bbox=box, order=3, display="block"),
        ]
        return Layout(elements=elements, page_count=2, pages=[page], title=TITLE)

    def crop(self, pdf_bytes, element, **kw) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + element.id.encode()

    def heading_fixes(self, elements) -> list[Fix]:
        return [
            Fix(
                element_id=e.id,
                kind=Kind.HEADING,
                status=Status.ACCEPTED,
                heading=HeadingFix(level=1, text=e.text or ""),
            )
            for e in elements
            if e.kind is Kind.HEADING
        ]

    def transcribe(self, element, png, *, client, settings, context_text=None) -> Fix:
        request = VisionRequest(
            step="equation",
            model=settings.main_model,
            prompt_version="equation-test",
            instructions="i",
            images=[png],
            context_text=context_text,
        )
        _, call = client.run(request, Check)  # schema irrelevant: the result is ignored
        return Fix(
            element_id=element.id,
            kind=Kind.EQUATION,
            status=Status.ACCEPTED,
            confidence=0.9,
            equation=EquationFix(latex="x^2", mathml=convert("x^2"), speech="x squared"),
            calls=[call],
        )


@pytest.fixture
def pipeline(monkeypatch) -> Pipeline:
    fake = Pipeline()
    monkeypatch.setattr(layout, "analyze", fake.analyze)
    monkeypatch.setattr(layout, "crop", fake.crop)
    monkeypatch.setattr(heading_step, "heading_fixes", fake.heading_fixes)
    monkeypatch.setattr(equation_step, "transcribe", fake.transcribe)
    monkeypatch.setattr(figure_step, "describe", fake.transcribe)
    monkeypatch.setattr(convert_cli, "get_settings", cli_settings)
    monkeypatch.delattr(models, "make_vision_client", raising=False)
    return fake


def run(*args: Any) -> int:
    return main(["convert", *map(str, args)])


# --------------------------------------------------------------------------- happy path


def test_convert_with_fake_writes_html_report_and_a_content_free_summary(
    pdf, tmp_path, pipeline, capsys
):
    out, report = tmp_path / "out" / "notes.html", tmp_path / "out" / "notes.json"
    assert run(pdf, "--out", out, "--fake", "--report", report) == 0
    captured = capsys.readouterr()

    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>") and PARAGRAPH in html
    assert html.count('<math display="block">') == 2
    # Placeholder answers must not pass for a conversion: the file says so first.
    assert html.index(convert_cli.FAKE_NOTICE) < html.index(PARAGRAPH)
    assert '<main>\n<p class="notice readablestem" role="note">' in html

    data = json.loads(report.read_text(encoding="utf-8"))
    assert set(data) == {"result", "checks", "axe"}
    assert "html" not in data["result"] and data["axe"] is None
    assert data["result"]["stats"]["model_calls"] == 2
    assert all(c["passed"] for c in data["checks"])

    for line in (
        "Pages:       1",
        "Elements:    4 (1 headings, 1 paragraphs, 0 list items, 2 equations, 0 figures)",
        "Model calls: 2",
        "(fake client, nothing billed)",
        "Checks:      static 17/17 passed",
        f"wrote {out}",
        f"wrote {report}",
    ):
        assert line in captured.out
    assert "accepted" in captured.out  # fix table header
    assert re.search(
        r"^Review:      \d+ decisions? needed.*, \d+ optional checks?$", captured.out, re.M
    )
    assert TITLE not in captured.out + captured.err  # never prints document text
    assert PARAGRAPH not in captured.out + captured.err
    assert "page 1/1 done" in captured.err


@pytest.mark.parametrize(("pages", "expected"), [("2", [1]), ("2,1,2", [0, 1])])
def test_pages_are_one_based_and_in_document_order(pdf, tmp_path, pipeline, pages, expected):
    assert run(pdf, "--out", tmp_path / "o.html", "--fake", "--pages", pages) == 0
    assert pipeline.analyze_pages == expected


def test_a_run_cap_that_cannot_hold_its_steps_is_refused_and_a_stopped_run_is_a_draft(
    pdf, tmp_path, pipeline, monkeypatch, capsys
):
    """Each step in flight holds a reservation against --max-usd, so a cap below one for each
    step that runs at once is refused when it is set (WS10.4): the run would stop before it
    began. Without --concurrency the run takes only as many steps as the cap can hold. A limit
    reached during the run stops items instead, and they wait for a decision."""
    monkeypatch.setattr(
        models,
        "make_vision_client",
        lambda settings, budget, *, fake: FakeVisionClient(budget=budget),
        raising=False,
    )
    out = tmp_path / "o.html"
    assert run(pdf, "--out", out, "--max-usd", "0.0001") == 2
    assert "raise the cap or run fewer steps at once" in capsys.readouterr().err
    assert not out.exists()
    assert run(pdf, "--out", out, "--max-usd", "0.04", "--concurrency", "4") == 2  # holds 1
    assert run(pdf, "--out", out, "--max-usd", "0.04") == 0  # as many at once as fit: 1
    assert '<meta name="readablestem-state" content="draft">' not in out.read_text("utf-8")
    # Items a limit stopped wait for a decision, and nothing is reviewed here: the file is a
    # draft and says so before anything else (SW21).
    one_call = cli_settings().model_copy(update={"max_model_calls_per_job": 1})
    monkeypatch.setattr(convert_cli, "get_settings", lambda: one_call)
    assert run(pdf, "--out", out, "--max-usd", "0.04") == 0
    html = out.read_text(encoding="utf-8")
    assert '<meta name="readablestem-state" content="draft">' in html
    assert re.search(r"<body[^>]*><p class=\"draft-mark\"[^>]*><strong>Draft:</strong>", html)
    # A name the person gave is kept, and a line says why the file is a draft.
    assert "your name is kept" in capsys.readouterr().out
    # Without --out the name says it too, as a draft downloaded from the web app does.
    assert run(pdf, "--max-usd", "0.04") == 0
    drafted = pdf.with_name(pdf.stem + "-draft.html")
    assert drafted.is_file() and not pdf.with_suffix(".html").exists()
    assert f"wrote {drafted}" in capsys.readouterr().out


def test_axe_flag_runs_axe_and_summarises_rule_ids(pdf, tmp_path, pipeline, monkeypatch, capsys):
    violations = [Check(name="axe.region", passed=False, severity="warning", code="region")]
    monkeypatch.setattr(html_checks, "axe_checks", lambda html: violations)
    assert run(pdf, "--out", tmp_path / "o.html", "--fake", "--axe") == 0
    assert "axe-core 1 rule(s) violated, 0 serious or critical: region" in capsys.readouterr().out


# --------------------------------------------------------------------------- errors


def test_missing_api_key_is_an_error(pdf, tmp_path, pipeline, monkeypatch, capsys):
    # WP1's real factory never raises: its client reads the key on the first request.
    clients: list[LazyKeyClient] = []

    def factory(settings, budget, *, fake):
        clients.append(LazyKeyClient(settings))
        return clients[-1]

    monkeypatch.setattr(models, "make_vision_client", factory, raising=False)
    monkeypatch.setattr(convert_cli, "get_settings", lambda: cli_settings(openai_api_key=None))
    assert run(pdf, "--out", tmp_path / "o.html", "--max-usd", "1") == 2
    err = capsys.readouterr().err
    assert err.startswith("error: OPENAI_API_KEY is not set")
    assert "step failed" not in err and not (tmp_path / "o.html").exists()
    assert sum(c.runs for c in clients) == 0  # caught before any element was processed


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ConfigError("OPENAI_API_KEY is not set (in .env)"), "OPENAI_API_KEY is not set (in .env)"),
        (UnknownModelError("no price for model 'gpt-x'"), "no price for model 'gpt-x'"),
    ],
)
def test_client_setup_error_on_the_first_request_is_an_error(
    pdf, tmp_path, pipeline, monkeypatch, capsys, error, message
):
    runs: list[str] = []

    class SetupFails:
        def run(self, request, schema, *, is_fallback=False):
            runs.append(request.step)
            raise error

    monkeypatch.setattr(
        models, "make_vision_client", lambda s, b, *, fake: SetupFails(), raising=False
    )
    # One step at a time: with several in flight a second one may start before the first fails.
    assert run(pdf, "--out", tmp_path / "o.html", "--max-usd", "1", "--concurrency", "1") == 2
    captured = capsys.readouterr()
    assert f"error: {message}\n" in captured.err and "Fixes:" not in captured.out
    assert not (tmp_path / "o.html").exists()  # no file with every item flagged
    assert len(runs) == 1  # the run stopped at the first element


def test_unpriced_model_is_an_error_before_converting(pdf, tmp_path, pipeline, monkeypatch, capsys):
    monkeypatch.setattr(
        models,
        "make_vision_client",
        lambda settings, budget, *, fake: FakeVisionClient(budget=budget),
        raising=False,
    )
    monkeypatch.setattr(convert_cli, "get_settings", lambda: cli_settings(main_model="gpt-x"))
    assert run(pdf, "--out", tmp_path / "o.html", "--max-usd", "1") == 2
    assert capsys.readouterr().err.startswith("error: no price for model 'gpt-x'")
    assert pipeline.analyze_pages is None and not (tmp_path / "o.html").exists()


@pytest.mark.parametrize(
    ("pages", "message"),
    [
        ("0", "page(s) 0 out of range"),
        ("3", "page(s) 3 out of range"),
        ("1,x", "--pages must be comma-separated page numbers"),
        (",", "out of range"),
    ],
)
def test_bad_pages_exit_2(pdf, tmp_path, pipeline, capsys, pages, message):
    assert run(pdf, "--out", tmp_path / "o.html", "--fake", "--pages", pages) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ") and message in err


def test_missing_and_unreadable_files_exit_2(tmp_path, pipeline, capsys):
    assert run(tmp_path / "nope.pdf", "--out", tmp_path / "o.html", "--fake") == 2
    assert "error: PDF not found" in capsys.readouterr().err
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"not a pdf")
    assert run(junk, "--out", tmp_path / "o.html", "--fake") == 2
    assert "error: cannot open" in capsys.readouterr().err


def test_never_overwrites_the_input_pdf(pdf, tmp_path, pipeline, monkeypatch, capsys):
    original = pdf.read_bytes()
    assert run(pdf, "--out", pdf, "--fake") == 2
    assert "is the input PDF" in capsys.readouterr().err
    monkeypatch.chdir(tmp_path)  # the same file through a relative path
    assert run(pdf, "--out", "notes.pdf", "--fake", "--report", "r.json") == 2
    assert run(pdf, "--out", "o.html", "--fake", "--report", "notes.pdf") == 2
    assert run(pdf, "--out", "o.html", "--fake", "--report", "o.html") == 2
    assert "must be different files" in capsys.readouterr().err
    assert pdf.read_bytes() == original


def test_layout_errors_exit_2_with_their_code(pdf, tmp_path, pipeline, monkeypatch, capsys):
    def too_long(pdf_bytes, *, pages=None, max_pages=None):
        raise LayoutError("too_many_pages", "too many pages")

    monkeypatch.setattr(layout, "analyze", too_long)
    assert run(pdf, "--out", tmp_path / "o.html", "--fake") == 2
    err = capsys.readouterr().err
    assert "too_many_pages" in err and "--pages" in err

    # a file that takes more memory than a conversion may use ends the same way, in one line
    def too_big(pdf_bytes, *, pages=None, max_pages=None):
        raise MemoryError("the file needs more memory than a conversion may use")

    monkeypatch.setattr(layout, "analyze", too_big)
    assert run(pdf, "--out", tmp_path / "o.html", "--fake") == 2
    err = capsys.readouterr().err
    assert "needed more memory than a conversion may use" in err and "Traceback" not in err


@pytest.mark.parametrize(
    "args",
    [
        [],  # neither --max-usd nor --fake
        ["--fake", "--max-usd", "1"],  # both
        ["--max-usd", "0"],
        ["--max-usd", "-1"],
        ["--max-usd", "abc"],
        ["--max-usd", "inf"],
        ["--max-usd", "nan"],
    ],
)
def test_spend_flags_are_required_exclusive_and_positive(pdf, tmp_path, args):
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["convert", str(pdf), "--out", str(tmp_path / "o.html"), *args])
    assert exc.value.code == 2

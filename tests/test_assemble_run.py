"""run.convert_pdf with layout and steps replaced by fakes (WP2/WP3 are separate packages).

The fake steps call the real `FakeVisionClient`, so spend reservations, call records and
`BudgetExceeded` behave exactly as they do with the real client.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import pytest
from latex2mathml.converter import convert
from pydantic import BaseModel

from readablestem.config import ConfigError, Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import (
    Element,
    EquationFix,
    FigureFix,
    Fix,
    HeadingFix,
    Kind,
    Status,
    inline_marker,
)
from readablestem.models.base import VisionRequest
from readablestem.models.fake import FakeVisionClient
from readablestem.models.pricing import UnknownModelError
from readablestem.pipeline import equation_step, figure_step, heading_step, layout, run, table_step
from readablestem.pipeline.layout import Layout, LayoutError
from readablestem.pipeline.run import CONTEXT_CHARS, PipelineOutput, convert_pdf

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SECRET = "SECRET-DOCUMENT-TEXT"


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


class EquationOut(BaseModel):
    latex: str
    confidence: float


class FigureOut(BaseModel):
    alt: str
    confidence: float


def fake_client(budget: JobBudget | None = None) -> FakeVisionClient:
    return FakeVisionClient(
        defaults={
            "equation": {"latex": r"v = \frac{d}{t}", "confidence": 0.95},
            "figure": {"alt": "A cart on a ramp.", "confidence": 0.9},
        },
        budget=budget,
    )


def el(eid: str, kind: Kind, page: int, order: int, **kw: Any) -> Element:
    return Element(id=eid, kind=kind, page=page, bbox=(72, 72, 172, 92), order=order, **kw)


def sample_layout() -> Layout:
    """Three pages: mixed content, two block equations, and a page with no model work."""
    long_text = "Velocity is a vector. " * 60  # ~1300 characters, to test truncation
    elements = [
        el("p1-e0", Kind.HEADING, 0, 0, text="Motion"),
        el(
            "p1-e1",
            Kind.PARAGRAPH,
            0,
            1,
            text=f"Speed is {inline_marker('p1-e2')} for a trip.",
        ),
        el("p1-e2", Kind.EQUATION, 0, 2, display="inline", parent_id="p1-e1"),
        el("p1-e3", Kind.EQUATION, 0, 3, display="block"),
        el("p1-e4", Kind.FIGURE, 0, 4, caption="Figure 1 A cart."),
        el("p1-e5", Kind.PARAGRAPH, 0, 5, text="The cart rolls down the ramp."),
        el("p2-e0", Kind.PARAGRAPH, 1, 6, text=long_text),
        el("p2-e1", Kind.EQUATION, 1, 7, display="block"),
        el("p2-e2", Kind.EQUATION, 1, 8, display="block"),
        el("p2-e3", Kind.PARAGRAPH, 1, 9, text="End of the worked example."),
        el("p3-e0", Kind.HEADING, 2, 10, text="Summary"),
    ]
    shuffled = elements[::2] + elements[1::2]  # layout order must not matter
    return Layout(elements=shuffled, page_count=3, pages=[0, 1, 2], title="Motion", lang="en")


MODEL_IDS = ["p1-e2", "p1-e3", "p1-e4", "p2-e1", "p2-e2"]  # reading order


@dataclass
class FakePipeline:
    """Installs fake layout/heading/equation/figure functions and records what they saw."""

    layout: Layout = field(default_factory=sample_layout)
    raise_in_step: dict[str, BaseException] = field(default_factory=dict)
    raise_in_crop: set[str] = field(default_factory=set)
    calls_per_step: int = 1
    step_models: tuple[str, ...] = ("gpt-6.1-sol",)  # model per call, cycled
    barrier: threading.Barrier | None = None
    step_delay_s: float = 0.0
    analyze_kwargs: dict[str, Any] = field(default_factory=dict)
    crop_threads: list[str] = field(default_factory=list)
    step_threads: list[str] = field(default_factory=list)
    stepped: list[str] = field(default_factory=list)
    contexts: dict[str, str | None] = field(default_factory=dict)
    active: int = 0
    max_active: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakePipeline:
        monkeypatch.setattr(layout, "analyze", self.analyze)
        monkeypatch.setattr(layout, "crop", self.crop)
        monkeypatch.setattr(heading_step, "heading_fixes", self.heading_fixes)
        monkeypatch.setattr(equation_step, "transcribe", self.transcribe)
        monkeypatch.setattr(figure_step, "describe", self.describe)
        monkeypatch.setattr(equation_step, "PROMPT_VERSION", "equation-declared")
        return self

    def analyze(self, pdf_bytes, *, pages=None, max_pages=None) -> Layout:
        self.analyze_kwargs = {"pages": pages, "max_pages": max_pages}
        return self.layout

    def crop(self, pdf_bytes, element, **kw) -> bytes:
        self.crop_threads.append(threading.current_thread().name)
        if element.id in self.raise_in_crop:
            raise RuntimeError(SECRET)
        return PNG_SIGNATURE + element.id.encode()

    def heading_fixes(self, elements) -> list[Fix]:
        return [
            Fix(
                element_id=e.id,
                kind=Kind.HEADING,
                status=Status.ACCEPTED,
                heading=HeadingFix(level=1 if e.page == 0 else 2, text=e.text or ""),
            )
            for e in elements
            if e.kind is Kind.HEADING
        ]

    def _enter(self, element: Element, context_text: str | None) -> None:
        with self._lock:
            self.stepped.append(element.id)
            self.step_threads.append(threading.current_thread().name)
            self.contexts[element.id] = context_text
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        if self.barrier is not None:
            self.barrier.wait()
        if self.step_delay_s:
            time.sleep(self.step_delay_s)
        if element.id in self.raise_in_step:
            raise self.raise_in_step[element.id]

    def _leave(self) -> None:
        with self._lock:
            self.active -= 1

    def _ask(self, client, step, prompt_version, png, context_text, schema):
        calls, parsed = [], None
        for n in range(self.calls_per_step):  # e.g. cheap model, then main model
            request = VisionRequest(
                step=step,
                model=self.step_models[n % len(self.step_models)],
                prompt_version=prompt_version,
                instructions="fixed instructions",
                images=[png],
                context_text=context_text,
            )
            parsed, call = client.run(request, schema)
            calls.append(call)
        return parsed, calls

    def transcribe(self, element, png, *, client, settings, context_text=None) -> Fix:
        try:
            self._enter(element, context_text)
            parsed, calls = self._ask(
                client, "equation", "equation-used", png, context_text, EquationOut
            )
        finally:
            self._leave()
        display = element.display or "block"
        return Fix(
            element_id=element.id,
            kind=Kind.EQUATION,
            status=Status.ACCEPTED,
            confidence=parsed.confidence,
            equation=EquationFix(
                latex=parsed.latex,
                mathml=convert(parsed.latex, display=display),
                speech="v equals d over t",
                display=display,
            ),
            calls=calls,
        )

    def describe(self, element, png, *, client, settings, context_text=None) -> Fix:
        try:
            self._enter(element, context_text)
            parsed, calls = self._ask(client, "figure", "figure-used", png, context_text, FigureOut)
        finally:
            self._leave()
        return Fix(
            element_id=element.id,
            kind=Kind.FIGURE,
            status=Status.ACCEPTED,
            confidence=parsed.confidence,
            figure=FigureFix(figure_type="diagram", alt=parsed.alt),
            calls=calls,
        )


@pytest.fixture
def fake(monkeypatch) -> FakePipeline:
    return FakePipeline().install(monkeypatch)


def fixes_by_id(output) -> dict[str, Fix]:
    return {f.element_id: f for f in output.result.fixes}


# --------------------------------------------------------------------------- happy path


def test_converts_a_document_end_to_end(fake):
    output = convert_pdf(b"%PDF", settings=settings(), client=fake_client(), pages=[0, 1, 2])
    result = output.result
    assert isinstance(output, PipelineOutput)
    assert fake.analyze_kwargs == {
        "pages": [0, 1, 2],
        "max_pages": settings().max_pages_per_job,
    }

    assert [e.order for e in result.elements] == list(range(11))
    assert [f.element_id for f in result.fixes] == [
        "p1-e0", "p1-e2", "p1-e3", "p1-e4", "p2-e1", "p2-e2", "p3-e0",
    ]  # fmt: skip
    assert {f.status for f in result.fixes} == {Status.ACCEPTED}
    assert set(output.crops) == set(MODEL_IDS)

    html = result.html
    assert '<p id="p1-e1">Speed is <math display="inline" id="p1-e2">' in html
    assert '<div class="equation" id="p2-e2"><math display="block">' in html
    assert 'alt="A cart on a ramp."' in html
    assert html.index('id="p1-e0"') < html.index('id="p2-e0"') < html.index('id="p3-e0"')
    assert output.checks and all(c.passed for c in output.checks)

    stats = result.stats
    assert stats.pages == 3
    assert stats.model_calls == 5
    assert stats.by_kind == {"heading": 2, "equation": 4, "figure": 1}
    assert stats.by_status == {"accepted": 7}
    assert stats.cost_usd > 0
    assert stats.cost_usd == pytest.approx(sum(f.cost_usd for f in result.fixes))
    assert [(p.page, p.elements, p.fixes) for p in stats.per_page] == [
        (0, 6, 4),
        (1, 4, 2),
        (2, 1, 1),
    ]
    assert sum(p.cost_usd for p in stats.per_page) == pytest.approx(stats.cost_usd)
    assert stats.latency_ms >= 0 and all(p.latency_ms >= 0 for p in stats.per_page)

    assert result.pipeline_version == run.PIPELINE_VERSION
    assert result.prompt_versions == {
        "equation": "equation-used",
        "figure": "figure-used",
        "table": table_step.PROMPT_VERSION,  # declared: no table in this document
    }
    assert (result.title, result.lang) == ("Motion", "en")


# --------------------------------------------------------------------------- context


def test_context_text_comes_from_neighbouring_text(fake):
    convert_pdf(b"%PDF", settings=settings(), client=fake_client())
    inline = fake.contexts["p1-e2"]
    assert inline == "Speed is [this equation] for a trip."

    assert fake.contexts["p1-e3"] == (
        "Speed is [equation] for a trip.\n[this equation]\nThe cart rolls down the ramp."
    )
    figure = fake.contexts["p1-e4"]
    assert "[this figure]" in figure and "The cart rolls down the ramp." in figure

    long_before = fake.contexts["p2-e1"]  # after a ~1300-character paragraph
    assert len(long_before) <= CONTEXT_CHARS + 40
    assert long_before.startswith("... ") and "\n[this equation]\n" in long_before

    for text in fake.contexts.values():
        assert text is not None and "⟦" not in text and "⟧" not in text


# --------------------------------------------------------------------------- budget


def budget(max_calls: int = 100, max_usd: float = 100.0, cap: float = 100.0) -> JobBudget:
    return JobBudget(guard=InMemorySpendGuard(cap_usd=cap), max_usd=max_usd, max_calls=max_calls)


def test_budget_exhaustion_stops_the_rest_and_still_assembles(fake):
    output = convert_pdf(
        b"%PDF", settings=settings(), client=fake_client(budget(max_calls=2)), concurrency=1
    )
    fixes = fixes_by_id(output)
    assert [fixes[i].status for i in MODEL_IDS] == [Status.ACCEPTED] * 2 + [Status.FAILED] * 3
    assert {fixes[i].reason for i in MODEL_IDS[2:]} == {"budget_job_calls"}
    assert fake.stepped == MODEL_IDS[:3]  # the 4th and 5th steps never started
    assert output.result.stats.model_calls == 2
    assert set(output.crops) == set(MODEL_IDS)  # originals kept for the flagged items
    html = output.result.html
    assert html.count('data-reason="budget_job_calls"') == 3
    assert all(c.passed for c in output.checks)
    # each step the limit stopped says so, with how far it had got
    assert [(n.step, n.reason, n.done, n.of) for n in output.facts.not_finished] == [
        ("equation", "cap_reached", 2, 4),
        ("figure", "cap_reached", 0, 1),
    ]


def test_calls_made_before_a_refusal_are_kept(monkeypatch):
    # the cheap model's call, then the escalation to the main model (a different request)
    cheap, main = settings().cheap_model, settings().main_model
    FakePipeline(calls_per_step=2, step_models=(cheap, main)).install(monkeypatch)
    output = convert_pdf(
        b"%PDF", settings=settings(), client=fake_client(budget(max_calls=3)), concurrency=1
    )
    first, second = (fixes_by_id(output)[i] for i in MODEL_IDS[:2])
    assert first.status is Status.ACCEPTED and len(first.calls) == 2
    assert second.status is Status.FAILED and second.reason == "budget_job_calls"
    assert len(second.calls) == 1 and second.cost_usd > 0  # billed, so counted
    assert output.result.stats.model_calls == 3


def test_daily_cap_scope_is_reported(fake):
    output = convert_pdf(
        b"%PDF", settings=settings(), client=fake_client(budget(cap=0.0001)), concurrency=1
    )
    assert {fixes_by_id(output)[i].reason for i in MODEL_IDS} == {"budget_daily"}
    assert output.result.stats.model_calls == 0


# --------------------------------------------------------------------------- isolation


def test_a_failing_step_fails_only_its_element_and_logs_no_content(monkeypatch, caplog):
    FakePipeline(raise_in_step={"p1-e4": RuntimeError(SECRET)}).install(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        output = convert_pdf(b"%PDF", settings=settings(), client=fake_client())
    fixes = fixes_by_id(output)
    assert (fixes["p1-e4"].status, fixes["p1-e4"].reason) == (Status.FAILED, "internal_error")
    assert all(fixes[i].status is Status.ACCEPTED for i in MODEL_IDS if i != "p1-e4")
    assert '<div class="flagged" id="p1-e4" data-status="failed"' in output.result.html
    assert SECRET not in caplog.text
    assert "figure step failed: RuntimeError" in caplog.text


def test_heading_step_failure_keeps_headings_as_paragraphs(fake, monkeypatch):
    def broken(elements):
        raise ValueError(SECRET)

    monkeypatch.setattr(heading_step, "heading_fixes", broken)
    output = convert_pdf(b"%PDF", settings=settings(), client=fake_client())
    fixes = fixes_by_id(output)
    assert (fixes["p1-e0"].status, fixes["p1-e0"].reason) == (Status.FAILED, "internal_error")
    assert '<p id="p1-e0">Motion</p>' in output.result.html
    assert all(c.passed for c in output.checks)


def test_crop_failure_skips_the_step(monkeypatch):
    fake = FakePipeline(raise_in_crop={"p1-e3"}).install(monkeypatch)
    output = convert_pdf(b"%PDF", settings=settings(), client=fake_client())
    fix = fixes_by_id(output)["p1-e3"]
    assert (fix.status, fix.reason) == (Status.FAILED, "crop_error")
    assert "p1-e3" not in fake.stepped and "p1-e3" not in output.crops
    assert "The original image is not available." in output.result.html


def test_a_fix_for_the_wrong_element_is_rejected(fake, monkeypatch):
    def confused(element, png, *, client, settings, context_text=None):
        return Fix(element_id="other", kind=Kind.EQUATION, status=Status.ACCEPTED)

    monkeypatch.setattr(equation_step, "transcribe", confused)
    output = convert_pdf(b"%PDF", settings=settings(), client=fake_client())
    eq_fixes = [f for f in output.result.fixes if f.kind is Kind.EQUATION]
    assert {(f.status, f.reason) for f in eq_fixes} == {(Status.FAILED, "internal_error")}


# --------------------------------------------------------------------------- progress, tracing


def test_an_exception_from_progress_aborts_the_run(monkeypatch):
    FakePipeline(step_delay_s=0.01).install(monkeypatch)

    def stop(done, total):
        raise KeyboardInterrupt  # e.g. a cancelled job

    started = time.perf_counter()
    with pytest.raises(KeyboardInterrupt):
        convert_pdf(b"%PDF", settings=settings(), client=fake_client(), progress=stop)
    assert time.perf_counter() - started < 5


class SetupFailsClient:
    """A client whose setup fails on its first request, as WP1's does without a key
    (`require_openai_key()` runs inside `run`) or with an unpriced model."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.runs = 0
        self._lock = threading.Lock()

    def run(self, request, schema, *, is_fallback=False):
        with self._lock:
            self.runs += 1
        raise self.error


@pytest.mark.parametrize(
    "error", [ConfigError("OPENAI_API_KEY is not set"), UnknownModelError("no price")]
)
def test_configuration_errors_stop_the_run_instead_of_failing_each_element(
    monkeypatch, caplog, error
):
    fake = FakePipeline().install(monkeypatch)
    client = SetupFailsClient(error)
    with caplog.at_level(logging.WARNING), pytest.raises(type(error)):
        convert_pdf(b"%PDF", settings=settings(), client=client, concurrency=1)
    assert client.runs == 1 and len(fake.stepped) == 1  # not once per element
    assert "stopped the run" in caplog.text and str(error) not in caplog.text


def install_release(monkeypatch, events: list[tuple[str, Any]]) -> None:
    """A `layout.release` like WP2's (the stub in this package has none) that logs calls."""
    monkeypatch.setattr(layout, "release", lambda pdf: events.append(("release", pdf)), False)


def raise_in_analyze(monkeypatch):
    def unreadable(pdf_bytes, *, pages=None, max_pages=None):
        raise LayoutError("too_many_pages", "too long")

    monkeypatch.setattr(layout, "analyze", unreadable)
    return LayoutError, {}


def raise_in_progress(monkeypatch):
    def progress(done, total):
        raise RuntimeError("job cancelled")

    return RuntimeError, {"progress": progress}


def raise_in_client(monkeypatch):
    return ConfigError, {"client": SetupFailsClient(ConfigError("OPENAI_API_KEY is not set"))}


@pytest.mark.parametrize("failure", [raise_in_analyze, raise_in_progress, raise_in_client])
def test_the_document_is_released_when_the_run_fails(monkeypatch, failure):
    FakePipeline().install(monkeypatch)
    events: list[tuple[str, Any]] = []
    install_release(monkeypatch, events)
    error, kwargs = failure(monkeypatch)
    kwargs.setdefault("client", fake_client())
    with pytest.raises(error):
        convert_pdf(b"%PDF", settings=settings(), **kwargs)
    assert [name for name, _ in events] == ["release"]


class RecordingTracer:
    def __init__(self) -> None:
        self.spans: list[tuple[str, dict[str, Any]]] = []
        self._lock = threading.Lock()

    @contextlib.contextmanager
    def span(self, name: str, **attrs: Any):
        record = (name, dict(attrs))
        with self._lock:
            self.spans.append(record)

        class Span:
            def update(self, **more: Any) -> None:
                record[1].update(more)

        yield Span()

    def flush(self) -> None:
        return None


def test_tracer_spans_are_content_free(fake):
    tracer = RecordingTracer()
    convert_pdf(b"%PDF", settings=settings(), client=fake_client(), tracer=tracer)
    names = [name for name, _ in tracer.spans]
    assert names.count("document") == 1 and names.count("page") == 3
    assert names.count("step") == len(MODEL_IDS) and "headings" in names and "assemble" in names
    step = next(attrs for name, attrs in tracer.spans if name == "step")
    assert {"step", "element_id", "page", "status", "model", "cost_usd", "calls"} <= set(step)
    document = next(attrs for name, attrs in tracer.spans if name == "document")
    assert document["model_calls"] == 5 and "reason" not in document  # no budget stop
    everything = repr(tracer.spans)
    for element in sample_layout().elements:
        for text in (element.text, element.caption):
            if text:
                assert text not in everything
    assert "A cart on a ramp." not in everything and "frac" not in everything


class FailingTracer:
    """A tracer whose spans fail to open, or fail when they close (e.g. a flush error)."""

    def __init__(self, *, on_enter: bool) -> None:
        self.on_enter = on_enter
        self.closed_with: list[type[BaseException] | None] = []

    @contextlib.contextmanager
    def span(self, name, **attrs):
        if self.on_enter:
            raise RuntimeError("tracing backend down")
        try:
            yield None
        except BaseException as exc:
            self.closed_with.append(type(exc))
            raise RuntimeError("flush failed on close") from None
        self.closed_with.append(None)
        raise RuntimeError("flush failed on close")

    def flush(self) -> None:
        return None


@pytest.mark.parametrize("on_enter", [True, False])
def test_a_broken_tracer_never_stops_a_conversion(fake, on_enter):
    tracer = FailingTracer(on_enter=on_enter)
    output = convert_pdf(b"%PDF", settings=settings(), client=fake_client(), tracer=tracer)
    assert {f.status for f in output.result.fixes} == {Status.ACCEPTED}
    assert output.result.html


def test_list_items_are_context_for_a_display_equation_between_them():
    """A worked solution as a numbered list: the equation inside step 1 is introduced by
    step 1 and followed by step 2, not by whatever paragraph came before the list."""
    elements = [
        el("p1-e0", Kind.PARAGRAPH, 0, 0, text="Unrelated paragraph before the list."),
        el("p1-e1", Kind.LIST_ITEM, 0, 1, text="Solution: the average velocity is",
           list_marker="1.", list_ordered=True, list_level=1),
        el("p1-e2", Kind.EQUATION, 0, 2, display="block"),
        el("p1-e3", Kind.LIST_ITEM, 0, 3, text="Discussion: the answer is positive.",
           list_marker="2.", list_ordered=True, list_level=1),
        el("p1-e4", Kind.PARAGRAPH, 0, 4, text="Unrelated paragraph after the list."),
    ]  # fmt: skip
    assert run.context_texts(elements)["p1-e2"] == (
        "Solution: the average velocity is\n[this equation]\nDiscussion: the answer is positive."
    )


# ------------------------------------------------------------- identical requests


def twin_figures(
    monkeypatch, answers: list[dict | None], *, first_is_late: bool = False
) -> tuple[FakeVisionClient, PipelineOutput]:
    """Two figures that are the same picture with the same text around them, on a client that
    answers a different thing each time it is asked. `first_is_late`: the first figure's step
    is slower to ask, so the second asks first."""
    elements = [
        el("p1-e0", Kind.FIGURE, 0, 0, caption="Option A"),
        el("p1-e1", Kind.FIGURE, 0, 1, caption="Option A"),
    ]
    pipeline = FakePipeline(layout=Layout(elements=elements, page_count=1, pages=[0], lang="en"))
    pipeline.install(monkeypatch)
    monkeypatch.setattr(layout, "crop", lambda pdf, element, **kw: PNG_SIGNATURE + b"same")
    if first_is_late:
        describe = pipeline.describe

        def slow_first(element, png, **kw):
            if element.id == "p1-e0":
                time.sleep(0.3)
            return describe(element, png, **kw)

        monkeypatch.setattr(figure_step, "describe", slow_first)
    asked = iter(answers)
    client = FakeVisionClient(responders={"figure": lambda request: next(asked)})
    output = convert_pdf(
        b"%PDF", settings=settings(), client=client, concurrency=2 if first_is_late else 1
    )
    return client, output


@pytest.mark.parametrize("first_is_late", [False, True])
def test_one_job_asks_an_identical_request_once(monkeypatch, first_is_late):
    client, output = twin_figures(
        monkeypatch,
        [{"alt": "A cart.", "confidence": 0.9}, {"alt": "A ball.", "confidence": 0.9}],
        first_is_late=first_is_late,
    )
    fixes = fixes_by_id(output)
    assert len(client.requests) == 1
    assert fixes["p1-e0"].figure.alt == fixes["p1-e1"].figure.alt
    # the first figure in reading order has the call, whichever asked first
    asked, shared = fixes["p1-e0"].calls[0], fixes["p1-e1"].calls[0]
    assert asked.cost_usd > 0 and not asked.shared
    assert shared.cost_usd == 0 and shared.input_tokens == 0 and shared.shared
    assert output.result.stats.cost_usd == asked.cost_usd
    assert output.result.stats.model_calls == 1
    assert [c.step for c in output.facts.calls] == ["figure"]


def test_a_failed_first_request_is_not_given_to_the_one_that_waited(monkeypatch):
    client, output = twin_figures(monkeypatch, [None, {"alt": "A ball.", "confidence": 0.9}])
    fixes = fixes_by_id(output)
    assert len(client.requests) == 2
    assert fixes["p1-e0"].status is not Status.ACCEPTED
    assert fixes["p1-e1"].figure.alt == "A ball."
    assert output.result.stats.model_calls == 2


def test_a_box_the_main_model_says_is_not_an_equation_is_words_or_a_figure_and_asks_nobody(
    monkeypatch,
):
    """The verdict is the trigger and the characters under the box decide the route: prose goes
    back as words (at the marker in a line, as a paragraph for a display), a box with no
    characters, only a drawing's labels (drawing ink at the box) or only symbols is a figure
    with alt text. Checked in the page a student is given, through the real equation and
    figure steps."""
    import pymupdf

    def crop(pdf, element, **kw) -> bytes:
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
        pixmap.set_rect(pixmap.irect, (30, 30, 30))
        return pixmap.tobytes("png")

    def box(number: int, text: str | None, display: str, ink_near: bool = False) -> Element:
        return el(
            f"p1-e{number}",
            Kind.EQUATION,
            0,
            number,
            display=display,
            text=text,
            parent_id="p1-e0" if display == "inline" else None,
            ink_near=ink_near,
        )

    document = Layout(
        elements=[
            el("p1-e0", Kind.PARAGRAPH, 0, 0, text=f"so {inline_marker('p1-e1')} holds"),
            box(1, "then", "inline"),
            box(2, "Where speed is small", "block"),
            box(3, None, "block"),
            box(4, "A → B ⊕ C", "block"),
            box(5, "AB AC BC", "block", ink_near=True),  # labels over a drawing
            box(6, "I am a TA", "block"),  # the same letters as labels, no drawing: a sentence
            box(7, "A B C D E", "block"),  # single characters only: labels, with or without ink
            # a sentence in a shaded example box: the fill is no drawing (layout), so no ink
            box(8, "The cart rests on the track", "block"),
        ],
        page_count=1,
        pages=[0],
        title="T",
        lang="en",
    )
    monkeypatch.setattr(layout, "analyze", lambda pdf, **kw: document)
    monkeypatch.setattr(layout, "crop", crop)
    monkeypatch.setattr(layout, "release", lambda pdf=None: None)
    client = FakeVisionClient(
        defaults={
            "equation": {"is_equation": False, "latex": "", "confidence": 0.9},
            "figure": {
                "figure_type": "chart",
                "decorative": False,
                "alt": "A bar chart of three values.",
                "confidence": 0.9,
            },
        },
        budget=JobBudget(guard=InMemorySpendGuard(cap_usd=1.0), max_usd=1.0, max_calls=100),
    )
    result = convert_pdf(b"%PDF-", settings=settings(), client=client).result
    assert "so then holds" in result.html  # a word in its line, where its mark was
    assert "Where speed is small" in result.html  # a display of words: a paragraph
    assert "I am a TA" in result.html and "The cart rests on the track" in result.html
    # no characters; symbols; labels over a drawing; labels of single characters
    assert result.html.count("A bar chart of three values.") == 4
    assert "<math" not in result.html and "⟦" not in result.html
    assert result.stats.required_decisions == 0
    assert {f.kind for f in result.fixes} == {Kind.FIGURE}

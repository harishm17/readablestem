"""A LaTeX source job end to end: `convert_source` has the shape of `pipeline.run.convert_pdf`
(`convert_pdf` calls it for a source envelope, `source.intake.wrap`), so the worker, the
conversion child, the step cache, the progress events and the spend accounting are the ones a
PDF uses.

1. The upload is unpacked into a private temporary folder (`web.archive_intake`: every limit
   applies again here, in the process that works on the bytes), linted, its main file found
   and its class and packages checked against `source.support` (`source.intake`).
2. LaTeXML runs on it inside the sandbox (`source.latexml`, `core.sandbox`): no network, a
   minimal root, the project read-only, time, memory and output caps. When the job would stop and
   LaTeXML left out a class or style file of the project, it runs once more with those files, in
   the time that is left (`_read_project`).
3. What LaTeXML said is read from its messages before the temporary folder goes
   (`source.report`), and the XHTML it wrote is read into elements and the fixes that need no
   model (`source.ltx_reader`): exact equations, tables, headings. The report is kept on the
   result (`DocumentResult.source_report`).
4. Each figure goes through the ordinary figure step with the project's own picture.
5. The ordinary assembler writes the HTML; the result says `origin="latex"`.

A source that cannot be converted raises `SourceFailed` with a content-free code; the job then
fails with a plain message and nothing partial is kept (`web.outcome.FAILURES`). A
source that would lose content outside a formula is one of them (`source.report.stop`): a
missing file, a brace left open, commands that are not defined. Its `detail` names the files
and commands for the job page only; it is stored with the job and never logged.
"""

from __future__ import annotations

import logging
import re
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Literal

from readablestem.config import Settings
from readablestem.core import sandbox, triage
from readablestem.core.page_checks import make
from readablestem.core.types import (
    ConversionOptions,
    ConversionOutput,
    DocumentResult,
    Element,
    Kind,
    ModelCall,
    Notice,
    SourceReport,
)
from readablestem.models.base import VisionClient
from readablestem.pipeline import assemble, decoration, html_checks, step_facts, text_pass
from readablestem.pipeline import notices as notice_rules
from readablestem.pipeline import options as run_options
from readablestem.pipeline import run as pipeline
from readablestem.source import intake, latexml, ltx_reader
from readablestem.source import report as source_report
from readablestem.web import archive_intake as arc
from readablestem.web.isolated_convert import ConversionFailed

log = logging.getLogger(__name__)

# The lock every source conversion takes, and how long one may wait for its turn (a conversion
# holds it little longer than `latexml.LIMITS.wall_s`; the job's own time limit is what ends a
# longer wait).
GATE_NAME = sandbox.SOURCE_LOCK  # also taken by a confined conversion child (`sandbox.confined`)
GATE_WAIT_S = 600.0

# `\documentclass[` with its options from the next line on. LaTeXML reads that line end into the
# first option (`\parreprint` for `reprint`: an undefined command), where LaTeX skips it. A `%`
# ends the line without one, and every line keeps its number.
_OPTIONS_BELOW = re.compile(rb"(\\documentclass[ \t]*\[)(?=[ \t]*\r?\n)")


class SourceFailed(ConversionFailed):
    """The source could not be converted; `code` becomes the job's error code and `detail`
    (names from the source: `source.report.stop`) the job's `error_detail`."""

    def __init__(self, code: str, detail: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass
class _SourceRun(pipeline._Run):
    """The pipeline's run state with the figures' pictures supplied, not cropped from a PDF."""

    images: dict[str, bytes] = field(default_factory=dict)

    def crop_and_submit(self, element: Element) -> None:
        png = self.images.get(element.id)
        if png is None:
            return  # decided before any model work (no picture: a required decision)
        self.raise_if_fatal()
        self.crops[element.id] = png
        if element.id in self.fixes:
            return
        import contextvars
        from functools import partial

        work = partial(
            pipeline._run_step,
            pipeline._Task(element, png, self.contexts.get(element.id)),
            client=self.client,
            settings=self.settings,
            stop=self.stop,
        )
        context = contextvars.copy_context()
        self.futures[self.pool.submit(lambda: context.run(work))] = element
        self.pages.add(element.page)

    def process_page(self, page: int, elements: list[Element]) -> None:
        for element in elements:
            if element.kind is Kind.FIGURE:
                self.crop_and_submit(element)
        self.pages.submitted(page)


def _project(blob: bytes, tmp: Path) -> tuple[Path, str, set[str], dict[str, bytes]]:
    """Unpack the upload under `tmp/project` and return it, the main file's path, the packages
    its files load, and the databases taken out of it because the author's own reference list
    replaces them (`intake.replaced_databases`). The same checks as the web process made: the
    zip limits, the lint, the main file, and a class or package refused by name
    (`intake.check_support`), which fails with the code and the name the upload page gives."""
    try:
        kind, hint, data = intake.unwrap(blob)
    except intake.EnvelopeError:
        raise SourceFailed("source_refused") from None
    project = tmp / "project"
    project.mkdir()
    databases: dict[str, bytes] = {}
    try:
        texts = intake.read_texts(kind, data)
        from readablestem.source import lint

        if lint.project_problem(texts) is not None:
            raise SourceFailed("source_refused")
        main = intake.find_main(texts, hint)
        try:
            intake.check_support(texts, main)
        except intake.SourceRefused as refused:  # named, like the stop LaTeXML's errors make
            key = "class" if refused.code == "source_unsupported_class" else "package"
            detail: dict[str, object] = {"items": [], "more": 0, key: refused.name}
            raise SourceFailed(refused.code, detail) from None
        if intake._is_beamer(texts[main]):
            raise SourceFailed("source_refused")
        if kind == "tex":
            (project / "main.tex").write_bytes(data)
        else:
            arc.extract(data, project)
            for path in lint.left_out(texts):  # a class or package file that fails the lint
                (project / path).unlink(missing_ok=True)
            for path in intake.replaced_databases(texts, main):
                databases[path] = (project / path).read_bytes()
                (project / path).unlink()
    except intake.SourceRefused:
        raise SourceFailed("source_refused") from None
    except arc.ArchiveRefused:
        raise SourceFailed("source_refused") from None
    path = project / main
    preamble, *body = re.split(rb"(\\begin\s*\{document\})", path.read_bytes(), maxsplit=1)
    path.write_bytes(b"".join([_OPTIONS_BELOW.sub(rb"\1%", preamble), *body]))
    return project, main, source_report.loaded_packages(texts), databases


def run_latexml(
    project: Path,
    main: str,
    out: Path,
    databases: Mapping[str, bytes] | None = None,
    *,
    own_files: bool = False,
    wall_s: int | None = None,
) -> bytes:
    """LaTeXML on the project in the sandbox; the XHTML it wrote. `SourceFailed` otherwise."""
    if not latexml.installed():
        raise SourceFailed("source_unavailable")
    try:
        outcome = latexml.convert(project, main, out, databases, own_files=own_files, wall_s=wall_s)
    except (sandbox.SandboxUnavailable, OSError):
        raise SourceFailed("source_unavailable") from None
    # The program hit its own limit, of time or of memory: a macro that calls itself, say.
    # The log cannot tell that from a very large source, so both end here.
    if outcome.timed_out:
        raise SourceFailed("source_timeout")
    # The second is Perl's own stop at the memory cap.
    if outcome.over_memory or (not outcome.ok and latexml.ran_out_of_memory(out)):
        raise SourceFailed("source_timeout", {"limit": "memory"})
    # Only when the machine had no room to start LaTeXML (`step`: the launcher's own). Once it runs
    # it starts nothing, so a full machine is never why it failed: the file is.
    if outcome.busy and outcome.step:
        raise SourceFailed("source_busy")
    document = out / latexml.DOC_PATH
    if not outcome.ok or not document.is_file():
        raise SourceFailed("source_failed")
    if document.stat().st_size > ltx_reader.MAX_XHTML_BYTES:
        raise SourceFailed("source_failed")
    return document.read_bytes()


def _read_word(blob: bytes) -> ltx_reader.Reading:
    """The reading of a Word file (envelope kind "docx"): the gate again (the web process's
    answer is not trusted here), the working copy, pandoc in the sandbox, then the reader.
    `SourceFailed` with the codes of a LaTeX source: nothing partial is kept."""
    from readablestem.source import docx_package, docx_reader
    from readablestem.source import pandoc as pandoc_step
    from readablestem.web.office_convert import OfficeRejected

    try:
        data = intake.unwrap(blob)[2]
        prepared = docx_package.prepare(data)
    except (intake.EnvelopeError, OfficeRejected):
        raise SourceFailed("source_refused") from None
    except (OSError, ValueError, zipfile.BadZipFile):
        raise SourceFailed("source_unreadable") from None
    try:
        with sandbox.exclusive(GATE_NAME, GATE_WAIT_S):  # one source program at a time
            result = pandoc_step.read("docx", prepared.working)
    except TimeoutError:
        raise SourceFailed("timeout") from None
    except (sandbox.SandboxUnavailable, OSError):
        raise SourceFailed("source_unavailable") from None
    if result.tree is None:
        if result.timed_out or result.failure == pandoc_step.NOT_FINISHED:  # time, memory or size
            raise SourceFailed("source_timeout")
        code = {
            pandoc_step.NO_PANDOC: "source_unavailable",
            pandoc_step.NO_SANDBOX: "source_unavailable",
            pandoc_step.BUSY: "source_busy",
        }
        raise SourceFailed(code.get(result.failure, "source_failed"))
    try:
        reading = docx_reader.read(prepared, result.tree)
    except docx_reader.ReadError:
        raise SourceFailed("source_unreadable") from None
    return reading


def _read_latex(
    project: Path,
    main: str,
    out: Path,
    loaded: set[str],
    databases: Mapping[str, bytes],
    *,
    own_files: bool = False,
    wall_s: int | None = None,
) -> tuple[ltx_reader.Reading, SourceReport]:
    """One run of LaTeXML (`run_latexml`) read into elements, with its report. `SourceFailed` when
    the job stops: LaTeXML failed, or the document would lose content (`source.report.stop`)."""
    try:
        xhtml = run_latexml(project, main, out, databases, own_files=own_files, wall_s=wall_s)
    except SourceFailed as failed:  # what LaTeXML said names the cause, when it can
        if failed.code == "source_failed" and not own_files:
            _stop_if_lost(source_report.parse(out, project=project, loaded=loaded))
        raise
    report = source_report.parse(out, project=project, loaded=loaded)
    try:
        xml = out / latexml.XML_PATH
        graphics = ltx_reader.graphics_of(xml.read_bytes(), project) if xml.is_file() else {}
        reading = ltx_reader.read(xhtml, project, graphics)
    except ltx_reader.ReadError:
        _stop_if_lost(report)
        raise SourceFailed("source_unreadable") from None
    report = source_report.with_marks(report, reading.marks, reading.error_nodes)
    report.figures = list(reading.figures)
    report.unread_words = reading.unread_words
    report.unread_pictures = reading.unread_pictures
    report.unread_start = reading.unread_start
    _stop_if_lost(report)
    return reading, report


# The ends of a run that name no cause in the source. When the run with the project's own files
# ends so (LaTeXML did not get to its end, or not in time), the job ends as the first run did.
_NO_CAUSE = frozenset(
    {"source_failed", "source_timeout", "source_unreadable", "source_busy", "source_unavailable"}
)


# The stops that the project's own files cannot undo: the document alone is too much for the limits,
# or a file is not in the upload.
_NOT_THE_FILES = frozenset({"source_timeout", "source_missing_file"})


def _read_project(blob: bytes, tmp: Path) -> tuple[ltx_reader.Reading, SourceReport]:
    """The reading of a LaTeX source and its report. When the job would stop and LaTeXML left out
    a class or style file of the project, it runs once more with those files, in the time left.
    That run may take little more than twice the first one's time: it reads the same document."""
    project, main, loaded, databases = _project(blob, tmp)
    out = tmp / "out"
    try:
        # One conversion at a time on this machine, so that the sandbox's tasks x address
        # space is the bound for the whole server (docs/security.md); others wait their turn.
        with sandbox.exclusive(GATE_NAME, GATE_WAIT_S):
            started = time.monotonic()
            try:
                return _read_latex(project, main, out, loaded, databases)
            except SourceFailed as failed:
                spent = int(time.monotonic() - started)
                wall_s = min(latexml.LIMITS.wall_s - spent, 2 * spent + 20)
                if (
                    wall_s <= 0
                    or failed.code in _NOT_THE_FILES
                    or not source_report.leaves_out_own_files(out, project, main)
                ):
                    raise
                for path in databases:  # as the first run began
                    (project / path).unlink(missing_ok=True)
                try:
                    return _read_latex(
                        project,
                        main,
                        tmp / "own",
                        loaded,
                        databases,
                        own_files=True,
                        wall_s=wall_s,
                    )
                except SourceFailed as again:
                    raise (failed if again.code in _NO_CAUSE else again) from None
    except TimeoutError:
        raise SourceFailed("timeout") from None
    except OSError:
        raise SourceFailed("source_unavailable") from None


def _stop_if_lost(report: SourceReport) -> None:
    """Stop the job when the source would lose content outside a formula
    (`source.report.stop`). Logs the counts, never a name."""
    found = source_report.stop(report)
    log.info(
        "source report: stop=%s %s", found[0] if found else None, source_report.summary(report)
    )
    if found is not None:
        raise SourceFailed(*found)


def convert_source(
    blob: bytes,
    *,
    settings: Settings,
    client: VisionClient,
    pages: list[int] | None = None,
    progress: pipeline.ProgressFn | None = None,
    concurrency: int = 4,
    notice: str | None = None,
    source_note: str | None = None,
    options: ConversionOptions | None = None,
    stage_progress: pipeline.StageProgressFn | None = None,
    step_cache: pipeline.StepCache | None = None,
    call_observer: Callable[[ModelCall], None] | None = None,
) -> ConversionOutput:
    """Convert the source in `blob` (`source.intake.wrap`). See the module docstring."""
    if options is None:
        options = ConversionOptions.from_settings(settings)
    with run_options.using(options):
        return _convert(
            blob,
            settings=settings,
            client=client,
            progress=progress,
            concurrency=concurrency,
            notice=notice,
            source_note=source_note,
            options=options,
            stage_progress=stage_progress,
            step_cache=step_cache,
            call_observer=call_observer,
        )


def _convert(
    blob: bytes,
    *,
    settings: Settings,
    client: VisionClient,
    progress: pipeline.ProgressFn | None,
    concurrency: int,
    notice: str | None,
    source_note: str | None,
    options: ConversionOptions,
    stage_progress: pipeline.StageProgressFn | None,
    step_cache: pipeline.StepCache | None,
    call_observer: Callable[[ModelCall], None] | None,
) -> ConversionOutput:
    started = time.perf_counter()
    watch = step_facts.Stopwatch()
    watch.stage("source")  # LaTeXML in its sandbox, then reading what it wrote
    pipeline._send(stage_progress, "layout")
    finish = partial(
        _finish,
        started=started,
        watch=watch,
        settings=settings,
        client=client,
        progress=progress,
        concurrency=concurrency,
        notice=notice,
        source_note=source_note,
        options=options,
        stage_progress=stage_progress,
        step_cache=step_cache,
        call_observer=call_observer,
    )
    try:
        kind = intake.unwrap(blob)[0]
    except intake.EnvelopeError:
        raise SourceFailed("source_refused") from None
    if kind == "docx":  # a Word file: read from the file itself, with no LaTeXML
        try:
            reading = _read_word(blob)
        except SourceFailed as failed:
            # the job page words the stop for a Word file (`web.views.source_stop_message`): the
            # PDF route is not taken from here, so what the instructor can do is said
            failed.detail = failed.detail or {"kind": "docx"}
            raise
        # What the reader left unread is kept on the stored result like a LaTeX source's, so the
        # job page, the review page's student note and `checked.unread_of` still say it when the
        # result is loaded again; nothing else of a Word file is in a report.
        left = reading.unread_words or reading.unread_pictures
        unread = SourceReport(
            unread_words=reading.unread_words, unread_pictures=reading.unread_pictures
        )
        return finish(reading, origin="docx", report=unread if left else None)
    with tempfile.TemporaryDirectory(prefix="rs-source-") as scratch:
        reading, report = _read_project(blob, Path(scratch))
    return finish(reading, origin="latex", report=report)


def _source_lines(report: SourceReport | None) -> list[Notice]:
    """The lines a source job has beyond its reader's own (`source_error`, `source_unread`): what
    LaTeX reported that the reader could not place, the pictures it could not find, and, for
    every source, that no compile witness ran (nothing compiles a source in a job yet, so the
    line is unconditional: the day a witness runs, it is made only when none did)."""
    found = [make("source_not_compared")]
    if report is not None and report.unplaced_errors:
        found.append(make("source_unplaced", count=report.unplaced_errors))
    if report is not None and report.figures:
        found.append(make("source_figure_missing", count=len(report.figures)))
    return found


def _finish(
    reading: ltx_reader.Reading,
    *,
    started: float,
    watch: step_facts.Stopwatch,
    settings: Settings,
    client: VisionClient,
    progress: pipeline.ProgressFn | None,
    concurrency: int,
    notice: str | None,
    source_note: str | None,
    options: ConversionOptions,
    stage_progress: pipeline.StageProgressFn | None,
    step_cache: pipeline.StepCache | None,
    call_observer: Callable[[ModelCall], None] | None,
    origin: Literal["latex", "docx"] = "latex",
    report: SourceReport | None = None,
) -> ConversionOutput:
    """From a reading to a stored result: the figure steps, the assembler, the checks."""
    # Addresses typed with no link, and references by number ("Figure 2", "Section 3"), get the
    # links the PDF text pass gives them; the links the file has are kept as they are.
    elements = text_pass.source_links(sorted(reading.elements, key=lambda e: e.order))
    for element in elements:  # a source has no pages to number (the reading's are estimates)
        element.page = 0
    page_list = [0]
    counts = Counter(e.kind.value for e in elements)
    pipeline._send(stage_progress, "layout", 1, 1, dict(counts))
    stop = pipeline._Stop()
    sending = pipeline._Sending(client, call_observer, stop)
    run = _SourceRun(
        pdf_bytes=b"",
        settings=settings,
        stage_progress=stage_progress,
        client=pipeline._cached(sending, step_cache, settings),
        pages=pipeline._Pages(page_list, progress),
        contexts=pipeline.context_texts(elements),
        pool=ThreadPoolExecutor(max_workers=max(1, concurrency), thread_name_prefix="step"),
        stop=stop,
        fixes=dict(reading.fixes),
        crops={},
        page_ms=Counter(),
        futures={},
        images=dict(reading.images),
    )
    watch.stage("steps")
    try:
        run.start_stages(elements)
        run.process_page(0, elements)
        run.collect(block=True)
    finally:
        run.pool.shutdown(wait=True, cancel_futures=True)
    decoration.settle(elements, run.fixes, run.crops, kept=assemble.KEPT_IMAGE_WORDS)  # WS6.4
    watch.stage("assemble")
    ordered = pipeline._ordered_fixes(elements, run.fixes)
    pipeline._send(stage_progress, "assemble")
    html = assemble.render_html(
        title=reading.title,
        lang=options.language or reading.lang,
        elements=elements,
        fixes=ordered,
        crops=run.crops,
        source_note=source_note,
        notice=notice,
        origin=origin,
        unread=(reading.unread_words, reading.unread_pictures),
        pipeline_version=pipeline.PIPELINE_VERSION,
    )
    pipeline._send(stage_progress, "checks")
    watch.stage("checks")
    checks = html_checks.static_checks(html)
    # A source has no pages: every request is about the document.
    facts = step_facts.gathered(
        (fact for fix in ordered for fact in step_facts.of_fix(fix, None)),
        watch,
        step_facts.capped(ordered),
    )
    wall_ms = round((time.perf_counter() - started) * 1000)
    triage.stamp(ordered)  # the risk band each decision was asked at
    stats = pipeline._stats(page_list, elements, ordered, run.page_ms, wall_ms)
    derived = [
        *notice_rules.from_fixes(elements, ordered),
        *notice_rules.from_runs(elements),
        *_source_lines(report),
    ]
    notices: list[Notice] = notice_rules.ordered(
        notice_rules.merge(derived, reading.notices), elements
    )
    result = DocumentResult(
        pipeline_version=pipeline.PIPELINE_VERSION,
        prompt_versions=pipeline._prompt_versions(ordered),
        title=reading.title,
        lang=options.language or reading.lang,
        elements=elements,
        fixes=ordered,
        stats=stats,
        html=html,
        stopped_by=run.stop.reason() if run.stop.scope is not None else None,
        html_checks=checks,
        notices=notices,
        lang_source="user" if options.language else "default",
        origin=origin,
        source_report=report,
    )
    log.info(
        "convert_source done: elements=%d fixes=%d calls=%d cost_usd=%.4f",
        len(elements),
        len(ordered),
        stats.model_calls,
        stats.cost_usd,
    )
    return ConversionOutput(result=result, crops=run.crops, facts=facts)

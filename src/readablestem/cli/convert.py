"""CLI: readablestem convert FILE.pdf --out OUT.html (--max-usd X | --fake) ...

FILE may also be a Word (.docx) or PowerPoint (.pptx) file, made into a tagged PDF first.

Runs the whole pipeline on one PDF and writes one HTML file. Model spend is capped twice:
`--max-usd` sets an in-memory spend guard
for this run, and `MAX_USD_PER_JOB` / `MAX_MODEL_CALLS_PER_JOB` cap the job. `--fake`
uses the offline fake model client instead (no API key, nothing billed); its answers are
placeholders, so the HTML then opens with a note saying it is an offline test run.

`--concurrency` is how many model steps run at once. Each one reserves its worst-case
cost before its request is sent and settles to the real cost afterwards, so with a small
`--max-usd` the concurrent reservations, not the spend, fill the cap: at 4 steps of about
$0.02 worst case each, a $0.10 cap refused a call after $0.016 had been spent. Without the
option the number is `MODEL_CONCURRENCY` (8), lowered to what the cap can hold
(`ops.limits.affordable_concurrency`); given, it is used as it is (1 reserves one call at
a time).

A real run checks its setup before converting anything: no API key for the provider
(OPENAI_API_KEY, or ANTHROPIC_API_KEY with MODEL_PROVIDER=anthropic) or a model
without a price is `error: ...` and exit 2. (WP1's client only reads the key on its first
request; without this check, every equation and figure would just come back flagged.)

The model's answers are kept for 7 days (`cli.kept_answers`), so the same file again, a file with
one page changed or a run that was stopped asks only for what is missing. `--fresh` asks for
everything again; `--fake` neither keeps nor reads any.

Output on the terminal is content-free: counts, cost, time and check codes, plus the
paths given and written. Document text (title, paragraphs, alt text, LaTeX) is never
printed; it is only in the HTML and the optional JSON report.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import sys
import threading
from collections import Counter
from collections.abc import Generator
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from readablestem.cli.kept_answers import KeptAnswers
    from readablestem.config import Settings
    from readablestem.core.budget import JobBudget
    from readablestem.core.types import Check, ConversionOutput, Fix
    from readablestem.models.base import VisionClient
    from readablestem.web import office_convert

# Shown at the top of the HTML from a --fake run: the offline client's answers are
# placeholders (WP1's OFFLINE_DEFAULTS), and the CLI has no review step to catch them.
FAKE_NOTICE = (
    "Offline test run: equations, figure descriptions and tables in this file are placeholders "
    "from a fake model, not conversions. Do not publish it."
)


# The most `--concurrency` takes; the default is `Settings.model_concurrency`.
MAX_CONCURRENCY = 16
# The model service has answered nothing for this long when the terminal says so.
WAIT_SAID_AFTER_S = 15.0


class _CliError(Exception):
    """Bad input or setup: printed as `error: ...`, exit code 2."""


def _setup_message(exc: Exception) -> str:
    # UnknownModelError is a KeyError, whose str() is the repr of its message.
    return str(exc.args[0]) if exc.args else type(exc).__name__


def _positive_usd(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected an amount in USD, got {value!r}") from None
    if not number > 0 or number == float("inf"):
        raise argparse.ArgumentTypeError(f"must be more than 0, got {value}")
    return number


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a whole number, got {value!r}") from None
    if not 1 <= number <= MAX_CONCURRENCY:
        raise argparse.ArgumentTypeError(f"must be 1 to {MAX_CONCURRENCY}, got {value}")
    return number


def register(
    group: argparse._SubParsersAction, top: argparse._SubParsersAction | None = None
) -> None:
    """Add this module's subcommands to `group` (top-level). Called by cli.main."""
    convert = group.add_parser(
        "convert",
        help="PDF -> accessible HTML (MathML, headings, alt text); needs --max-usd or --fake",
    )
    convert.add_argument("pdf", type=Path, help="input PDF")
    convert.add_argument(
        "--out",
        type=Path,
        help="output HTML file (default: the input's name with .html, beside it); a file with "
        "decisions still open is a draft, and a default name then ends in -draft",
    )
    convert.add_argument("--pages", help="1-based page numbers, comma separated (default: all)")
    spend = convert.add_mutually_exclusive_group(required=True)
    spend.add_argument(
        "--max-usd",
        type=_positive_usd,
        help="spend cap for this run in USD (the job cap MAX_USD_PER_JOB also applies)",
    )
    spend.add_argument(
        "--fake", action="store_true", help="offline fake model client: no API calls, no cost"
    )
    convert.add_argument(
        "--concurrency",
        type=_positive_int,
        default=None,
        help="model steps run at once (default: MODEL_CONCURRENCY, lowered to what --max-usd "
        "can hold); each reserves its worst-case cost from --max-usd until it settles, so a "
        "small cap fills sooner with more",
    )
    convert.add_argument(
        "--fresh",
        action="store_true",
        help="ask the model for everything again, also what it answered in the last 7 days",
    )
    convert.add_argument("--report", type=Path, help="also write the full result as JSON")
    convert.add_argument(
        "--axe", action="store_true", help="also run axe-core in headless Chromium"
    )
    convert.set_defaults(func=_cmd_convert)


# --------------------------------------------------------------------------- input


def _page_count(pdf_bytes: bytes, path: Path) -> int:
    import pymupdf

    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            return doc.page_count
    except Exception:  # pymupdf raises several types for unreadable files
        raise _CliError(f"cannot open {path} as a PDF") from None


def _parse_pages(spec: str | None, page_count: int, path: Path) -> list[int] | None:
    """--pages "1,3" -> [0, 2] (0-based), checked against the file's page count."""
    if spec is None:
        return None
    try:
        numbers = [int(p) for p in spec.split(",") if p.strip()]
    except ValueError:
        raise _CliError(f"--pages must be comma-separated page numbers, got {spec!r}") from None
    bad = [n for n in numbers if not 1 <= n <= page_count]
    if bad or not numbers:
        shown = ", ".join(map(str, bad)) or repr(spec)
        raise _CliError(f"page(s) {shown} out of range; {path} has pages 1-{page_count}")
    return [n - 1 for n in sorted(set(numbers))]  # document order, each page once


def _check_model_setup(settings: Settings) -> None:
    """Fail before converting if a real run cannot make a single model call.

    The real client reads the API key lazily and prices each request as it goes, so
    neither problem would surface until the steps run, one element at a time.
    """
    from readablestem.config import ConfigError
    from readablestem.models.pricing import UnknownModelError, price_for

    try:
        settings.require_provider_key()  # the key itself is not kept or printed
        for model in dict.fromkeys([settings.main_model, settings.cheap_model]):
            price_for(model)
    except (ConfigError, UnknownModelError) as exc:
        raise _CliError(_setup_message(exc)) from None


def _make_client(settings: Settings, budget: JobBudget, *, fake: bool) -> VisionClient:
    """`models.make_vision_client`, with a setup problem as this command's message."""
    from readablestem import models
    from readablestem.config import ConfigError
    from readablestem.models.pricing import UnknownModelError

    try:
        return models.make_vision_client(settings, budget, fake=fake)
    except (ConfigError, UnknownModelError) as exc:
        raise _CliError(_setup_message(exc)) from None


# --------------------------------------------------------------------------- output

# What each budget reason means in a CLI run. The run cap is an InMemorySpendGuard, which
# reports the scope "daily" (it stands in for the web app's daily cap).
_BUDGET_LIMITS = {
    "budget_daily": "the --max-usd cap for this run",
    "budget_job_usd": "MAX_USD_PER_JOB",
    "budget_job_calls": "MAX_MODEL_CALLS_PER_JOB",
}


def _progress(done: int, total: int) -> None:
    print(f"page {done}/{total} done", file=sys.stderr, flush=True)


@contextlib.contextmanager
def _says_why_it_waits() -> Generator[None]:
    """Within the block, a line on stderr when the model service does not answer and the requests
    wait for it (`models.base.next_send`), and one when the run goes on."""
    from readablestem.models.base import LONG_OUTAGE_S, failing_for  # (slow to load)

    ended = threading.Event()

    def watch() -> None:
        waiting = False
        while not ended.wait(1.0):
            if not waiting and failing_for() >= WAIT_SAID_AFTER_S:
                waiting = True
                minutes = round(LONG_OUTAGE_S / 60)
                text = f"The model service does not answer. Waiting up to {minutes} minutes for it."
                print(f"{text} Ctrl+C stops.", file=sys.stderr, flush=True)
            elif waiting and not failing_for():
                waiting = False
                print("Going on.", file=sys.stderr, flush=True)

    threading.Thread(target=watch, name="says-why-it-waits", daemon=True).start()
    try:
        yield
    finally:
        ended.set()


def _check_summary(checks: list[Check]) -> str:
    failed = [c for c in checks if not c.passed]
    text = f"{len(checks) - len(failed)}/{len(checks)} passed"
    if failed:
        text += " (failed: " + ", ".join(f"{c.code} [{c.severity}]" for c in failed) + ")"
    return text


def _axe_summary(checks: list[Check]) -> str:
    if any(c.code == "skipped" for c in checks):
        return (
            "skipped (needs the browser group: uv sync --group browser && "
            "uv run playwright install chromium)"
        )
    if any(c.code == "axe_error" for c in checks):
        return "could not run (browser error; the HTML was still written)"
    violations = [c for c in checks if not c.passed]
    if not violations:
        return "no violations"
    errors = sum(c.severity == "error" for c in violations)
    rules = ", ".join(c.code or c.name for c in violations)
    return f"{len(violations)} rule(s) violated, {errors} serious or critical: {rules}"


def _fix_table(output: ConversionOutput) -> list[str]:
    from readablestem.core.types import Kind, Status

    fixes = output.result.fixes
    statuses = [s for s in Status if any(f.status is s for f in fixes)]
    if not statuses:
        return ["  (no headings, equations, figures or tables found)"]
    width = max(len(s.value) for s in statuses) + 2
    lines = ["  " + f"{'kind':<10}" + "".join(f"{s.value:>{width}}" for s in statuses)]
    first = (Kind.HEADING, Kind.EQUATION, Kind.FIGURE, Kind.TABLE)
    others = sorted({f.kind for f in fixes} - set(first), key=lambda kind: kind.value)
    for kind in (*first, *others):
        row = [sum(1 for f in fixes if f.kind is kind and f.status is s) for s in statuses]
        if any(row):
            lines.append("  " + f"{kind.value:<10}" + "".join(f"{n:>{width}}" for n in row))
    return lines


def _review_summary(fixes: list[Fix]) -> str:
    """'3 decisions needed (1 equation, 2 headings), 18 optional items': what the
    review screen will ask for (a group of repeated headings is one decision)."""
    from readablestem.core import triage

    load = triage.review_load(fixes)
    kinds = ", ".join(
        f"{n} {kind}{'' if n == 1 else 's'}" for kind, n in sorted(load.required_by_kind.items())
    )
    decisions = load.required_decisions
    text = f"{decisions} {'decision' if decisions == 1 else 'decisions'} needed"
    if kinds:
        text += f" ({kinds})"
    return text + f", {load.optional} optional {'check' if load.optional == 1 else 'checks'}"


def _print_summary(
    output: ConversionOutput,
    checks: list[Check],
    axe: list[Check] | None,
    *,
    fake: bool,
    paid_usd: float,
    kept: KeptAnswers,
    cap_usd: float,
    concurrency: int,
) -> None:
    from readablestem.cli.kept_answers import KEPT_DAYS
    from readablestem.core.types import Kind

    result, stats = output.result, output.result.stats
    kinds = {k: sum(1 for e in result.elements if e.kind is k) for k in Kind}
    print(f"Pages:       {stats.pages}")
    print(
        f"Elements:    {len(result.elements)} ({kinds[Kind.HEADING]} headings, "
        f"{kinds[Kind.PARAGRAPH]} paragraphs, {kinds[Kind.LIST_ITEM]} list items, "
        f"{kinds[Kind.EQUATION]} equations, {kinds[Kind.FIGURE]} figures"
        + (f", {kinds[Kind.TABLE]} tables)" if kinds[Kind.TABLE] else ")")
    )
    print("Fixes:")
    for line in _fix_table(output):
        print(line)
    print(f"Review:      {_review_summary(result.fixes)}")
    if result.notices:  # codes only (content-free), as the job page lists them
        counts = Counter(n.code for n in result.notices)
        print("Notices:     " + ", ".join(f"{code} {n}" for code, n in sorted(counts.items())))
    print(f"Language:    {result.lang} ({result.lang_source})")
    note = "fake client, nothing billed" if fake else f"cap ${cap_usd:.2f}"
    print(f"Model calls: {stats.model_calls - kept.reused_calls}")
    print(f"Cost:        ${paid_usd:.4f} ({note})")
    if kept.reused:
        print(
            f"Kept:        {kept.reused} answer{'' if kept.reused == 1 else 's'} of earlier runs "
            f"used again, which had cost ${kept.reused_usd:.4f} (--fresh asks again)"
        )
    if kept.written:
        print(
            f"Answers:     {kept.written} new, kept in {kept.folder} (they hold the document's "
            f"text; a convert after {KEPT_DAYS} days deletes them)"
        )
    print(f"Time:        {stats.latency_ms / 1000:.1f} s")
    reasons = [f.reason or "" for f in result.fixes]
    budget = sorted({r for r in reasons if r.startswith("budget_")})
    if budget:
        stopped = sum(1 for r in reasons if r in budget)
        limits = ", ".join(f"{r}: {_BUDGET_LIMITS.get(r, 'spend limit')}" for r in budget)
        print(f"Budget:      stopped early ({limits}); {stopped} item(s) kept as originals")
        if "budget_daily" in budget and not fake and concurrency > 1:
            # Reservations of in-flight steps count against the cap until they settle.
            print(
                f"             {concurrency} steps at once each hold a worst-case "
                "reservation; with a small --max-usd try --concurrency 1"
            )
    print(f"Checks:      static {_check_summary(checks)}")
    if axe is not None:
        print(f"             axe-core {_axe_summary(axe)}")


def _write_report(path: Path, output: ConversionOutput, checks: list[Check], axe: Any) -> None:
    report = {
        "result": output.result.model_dump(mode="json", exclude={"html"}),
        "checks": [c.model_dump(mode="json") for c in checks],
        "axe": None if axe is None else [c.model_dump(mode="json") for c in axe],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- command


def _pdf_bytes(path: Path, settings: Settings) -> tuple[bytes, office_convert.Census | None]:
    """The file's bytes; a Word or PowerPoint file is made into a tagged PDF first, in the
    same limited child process the web app uses (T3-30), and comes with the census of what
    that route did with it (None for a PDF)."""
    from readablestem.web import office_convert, uploads

    data = path.read_bytes()
    if not uploads.is_office_upload(data):
        return data, None
    if not office_convert.input_kinds(settings):
        raise _CliError("LibreOffice is not installed (or OFFICE_INPUT_ENABLED is false)")
    try:
        return uploads.convert_office_isolated(
            data,
            soffice=office_convert.soffice_command(settings.soffice_path),
            timeout_s=settings.office_timeout_s,
        )
    except uploads.UploadRejected as exc:
        raise _CliError(f"cannot read {path}: {exc.code}") from None


def _draft_name(path: Path) -> Path:
    """`notes.html` -> `notes-draft.html`: how a draft is named (`web.output.file_name`)."""
    from readablestem.web.output import DRAFT_SUFFIX

    return path.with_name(f"{path.stem}{DRAFT_SUFFIX}{path.suffix}")


def _cmd_convert(args: argparse.Namespace) -> int:
    try:
        return _convert(args)
    except _CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _convert(args: argparse.Namespace) -> int:
    from readablestem.cli.kept_answers import KeptAnswers, StoppableGuard, ends_on_ctrl_c
    from readablestem.config import get_settings
    from readablestem.core import triage
    from readablestem.core.budget import JobBudget
    from readablestem.core.childenv import limit_arenas
    from readablestem.pipeline.assemble import draft_banner, mark_draft
    from readablestem.pipeline.html_checks import axe_checks
    from readablestem.pipeline.layout import LayoutError
    from readablestem.pipeline.run import FATAL_ERRORS, convert_pdf

    settings = get_settings()
    if not args.pdf.is_file():
        raise _CliError(f"PDF not found: {args.pdf}")
    # Without --out the file is named for the input; a draft's name ends in -draft, as a draft
    # downloaded from the web app does, and whether it is one is known after the conversion.
    default_out = args.pdf.with_suffix(".html")
    named = (args.out,) if args.out is not None else (default_out, _draft_name(default_out))
    for target in (*named, args.report):
        if target is None:
            continue
        if target.is_dir():
            raise _CliError(f"{target} is a directory; give a file path")
        if target.resolve() == args.pdf.resolve():
            raise _CliError(f"{target} is the input PDF; choose another output path")
    if (
        args.report is not None
        and args.out is not None
        and args.report.resolve() == args.out.resolve()
    ):
        raise _CliError("--report and --out must be different files")
    pdf_bytes, census = _pdf_bytes(args.pdf, settings)
    pages = _parse_pages(args.pages, _page_count(pdf_bytes, args.pdf), args.pdf)

    cap_usd = settings.max_usd_per_job if args.fake else args.max_usd
    concurrency = args.concurrency
    if concurrency is None:
        from readablestem.ops.limits import affordable_concurrency

        concurrency = affordable_concurrency(
            settings, budget_usd=min(cap_usd, settings.max_usd_per_job)
        )
    if not args.fake:
        from readablestem.ops.limits import run_cap_problem

        if problem := run_cap_problem(
            settings, min(cap_usd, settings.max_usd_per_job), concurrency
        ):
            raise _CliError(f"--max-usd: {problem}")
    guard = StoppableGuard(cap_usd=cap_usd)
    budget = JobBudget(
        guard=guard,
        max_usd=settings.max_usd_per_job,
        max_calls=settings.max_model_calls_per_job,
        wait_until=math.inf,
        stopped=lambda: guard.stopping,
    )
    if not args.fake:
        _check_model_setup(settings)
    client = _make_client(settings, budget, fake=args.fake)
    kept = KeptAnswers(fresh=args.fresh)
    limit_arenas()
    try:
        with ends_on_ctrl_c(guard, kept), _says_why_it_waits():
            output = convert_pdf(
                pdf_bytes,
                settings=settings,
                client=client,
                pages=pages,
                progress=_progress,
                concurrency=concurrency,
                notice=FAKE_NOTICE if args.fake else None,
                step_cache=None if args.fake else kept,
            )
    except FATAL_ERRORS as exc:  # the client's own setup failed on its first request
        raise _CliError(_setup_message(exc)) from None
    except LayoutError as exc:
        hint = (
            f" (more than MAX_PAGES_PER_JOB={settings.max_pages_per_job}; pick pages with --pages)"
            if exc.code == "too_many_pages"
            else ""
        )
        raise _CliError(f"cannot convert {args.pdf}: {exc.code}{hint}") from None
    except MemoryError:  # as the web's "conversion_oom"
        raise _CliError(
            f"cannot convert {args.pdf}: this PDF needed more memory than a conversion may use. "
            "Try splitting it into smaller parts."
        ) from None

    if census is not None:  # what the PDF route left out or kept open, as on the job page
        from readablestem.web import office_census

        output.result.notices = office_census.with_notices(
            output.result.notices, census, output.result.origin
        )
    html = output.result.html
    checks = output.result.html_checks
    axe = axe_checks(html) if args.axe else None
    # There is no review step here, so a file with decisions open is a draft: it says so first
    # and is worded for the person who checks it, as the draft downloaded from the web app is
    # (SW21; `web.routes.jobs.served_html`). The checks read the HTML as the pipeline wrote it.
    still_open = triage.open_decisions(output.result.fixes)
    out = args.out or default_out
    if still_open:
        from readablestem.pipeline.assemble import CHECKER
        from readablestem.web.review import rerender_html

        html = mark_draft(
            rerender_html(
                output.result.model_copy(deep=True),
                output.crops,
                audience=CHECKER,
                notice=FAKE_NOTICE if args.fake else None,
            ),
            still_open,
        )
        if args.out is None:
            out = _draft_name(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    if args.report:
        _write_report(args.report, output, checks, axe)

    _print_summary(
        output,
        checks,
        axe,
        fake=args.fake,
        paid_usd=output.result.stats.cost_usd if args.fake else guard.spent_usd(),
        kept=kept,
        cap_usd=min(cap_usd, settings.max_usd_per_job),
        concurrency=concurrency,
    )
    print(f"wrote {out}")
    if still_open:
        print(f"Draft:       the file opens with “{draft_banner(still_open)}”")
        if args.out is not None:
            print("             It is a draft because decisions are still open; your name is kept.")
    if args.report:
        print(f"wrote {args.report}")
    return 0

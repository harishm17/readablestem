"""CLI: `readablestem demo build` and `demo rerender`, the converted page the site shows.

`build` can call a model, so it takes `--max-usd` (a hard cap enforced by an
`InMemorySpendGuard` before each request) or `--fake` (an offline `FakeVisionClient` with no
recorded answers: every call is refused at zero cost, so a fake run checks the plumbing).

Dates are taken here (`--date`, default today); library code never reads the clock.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import re
from pathlib import Path
from typing import Any

from readablestem.cli.args import error as _error
from readablestem.cli.args import iso_date as _iso_date
from readablestem.cli.args import positive_float as _positive_float
from readablestem.cli.args import positive_int as _positive_int

OPENSTAX_CACHE = Path(".cache/openstax")
IMAGE_CACHE = Path(".cache/eval/images")
DEMO_DIR = Path("src/readablestem/web/demo")
DEFAULT_MAX_CALLS = 5000


def _default(path: Path) -> Path:
    from readablestem.cli.main import project_root

    return project_root() / path


def _shown(path: Path) -> str:
    """Path relative to the project root when inside it (reports never hold home paths)."""
    from readablestem.cli.main import project_root

    try:
        return path.resolve().relative_to(project_root().resolve()).as_posix()
    except ValueError:
        return path.name


def _add_spend_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-usd",
        type=_positive_float,
        help="hard spend cap for this run in USD (required unless --fake)",
    )
    parser.add_argument(
        "--fake",
        action="store_true",
        help="offline FakeVisionClient: no API calls, plumbing check only",
    )
    parser.add_argument(
        "--max-calls",
        type=_positive_int,
        default=DEFAULT_MAX_CALLS,
        help=f"cap on model calls (default {DEFAULT_MAX_CALLS})",
    )
    parser.add_argument(
        "--main-model",
        metavar="ID",
        help="main model (default: the setting, e.g. claude-opus-5-6)",
    )
    parser.add_argument(
        "--cheap-model",
        metavar="ID",
        help="cheap model (default: the setting, e.g. claude-sonnet-5-6)",
    )
    parser.add_argument(
        "--profile",
        choices=["production"],
        help="run under the production profile (ops/production.profile.toml) instead of this "
        "environment's settings; the report then names the profile and its hash, and without "
        "it says 'development settings' unless the settings are the profile's",
    )


def _cached(args: argparse.Namespace, settings: Any, client: Any) -> Any:
    """`client` behind the answers file when the run has one (`--answers`)."""
    if args.answers is None:
        return client
    from readablestem.eval.answers import CachedClient

    return CachedClient(client, args.answers, settings)


def _make_client(args: argparse.Namespace, settings: Any) -> tuple[Any, str] | str:
    """(client, label), or an error message. Every request reserves spend first."""
    from readablestem.config import ConfigError
    from readablestem.core.budget import InMemorySpendGuard, JobBudget
    from readablestem.models.fake import FakeVisionClient

    if not args.fake and args.max_usd is None:
        return "--max-usd is required for real model calls (or pass --fake)"
    cap = args.max_usd if args.max_usd is not None else math.inf
    if not args.fake:
        from readablestem.ops.limits import run_cap_problem

        if problem := run_cap_problem(settings, cap):
            return f"--max-usd: {problem}"
    budget = JobBudget(InMemorySpendGuard(cap_usd=cap), max_usd=cap, max_calls=args.max_calls)
    if args.fake:
        return FakeVisionClient(budget=budget), "fake"
    from readablestem.models import make_live_client

    try:
        # Checks the key before any work, not on the first call.
        client = make_live_client(settings, budget)
    except ConfigError as exc:
        return str(exc)
    return _cached(args, settings, client), settings.model_provider


def _settings() -> Any:
    from readablestem.config import get_settings

    return get_settings().model_copy(update={"table_search_unlimited": True})


def _settings_for(args: argparse.Namespace) -> Any:
    """The settings with this run's `--main-model` and `--cheap-model` applied; an error
    message (str) when they do not make valid settings."""
    from pydantic import ValidationError

    from readablestem.config import with_models

    base = _settings()
    if getattr(args, "profile", None) == "production":
        base = base.production_profile()
    try:
        return with_models(
            base,
            main_model=getattr(args, "main_model", None),
            cheap_model=getattr(args, "cheap_model", None),
        )
    except ValidationError as exc:
        reasons = "; ".join(str(e["msg"]).removeprefix("Value error, ") for e in exc.errors())
        return f"invalid model settings: {reasons}"


_BODY_OPEN = re.compile(r"<body\b[^>]*>", re.IGNORECASE)


# Marks a demo built with the offline client; `ops.launch` refuses to call it finished.
PLACEHOLDER_ATTR = 'data-readablestem-demo="placeholder"'


# The note is a light box (white, black text) in every colour scheme, so its links get their
# own light-scheme colours: the document's `color-scheme: light dark` would otherwise give
# them the dark scheme's pale blue on this white box (2.39:1). In forced colours the system
# link colours apply; the box's own colours then drop out too. Only the note is styled here;
# the converted document keeps its own CSS.
DEMO_NOTE_CSS = """\
.demo-note a:link { color: #0b3d91; }
.demo-note a:visited { color: #5b2a86; }
.demo-note a:hover { color: #072b66; }
.demo-note :focus-visible { outline: 3px solid #0b3d91; outline-offset: 2px; }
.demo-note summary { cursor: pointer; font-weight: 700; }
.demo-note p, .demo-note details details { margin: 0.5em 0 0; }
.demo-note details details { padding-bottom: 0.5em; }
.demo-note .demo-back { margin: 0; }
.demo-note { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0 1em; }
.demo-note .demo-back, .demo-about > summary { font-size: 0.9em; }
.demo-note .demo-back a { display: inline-block; }
.demo-note .demo-back a, .demo-about > summary { padding: 0.6em 0; }
.demo-about[open] { flex-basis: 100%; }
@media (min-width: 40em), print {
  @supports selector(::details-content) {
    .demo-note { display: block; }
    .demo-note .demo-back { font-size: 1em; }
    .demo-note .demo-back a { padding: 0.25em 0 0; }
    .demo-about::details-content { content-visibility: visible; display: block; }
    .demo-about > summary { display: none; }
  }
}
@media (forced-colors: active) {
  .demo-note a:link { color: LinkText; }
  .demo-note a:visited { color: VisitedText; }
  .demo-note :focus-visible { outline-color: Highlight; }
}
"""
_HEAD_CLOSE = re.compile(r"</head\s*>", re.IGNORECASE)


def demo_note_html(
    page: Any,
    *,
    date: str,
    source_url: str | None = None,
    placeholder: bool = False,
    teacher_support: bool = False,
) -> str:
    """Short accessible note placed above the converted page in the public demo.

    The way back, then what this is, with the licence, the original page and the other notes in
    a disclosure. In a narrow window it is one line, the way back beside a closed "About this
    demo", so the page itself starts sooner (`DEMO_NOTE_CSS`). It links back to the app
    and, when `source_url` is given, to the source code (the service's pages all link it; the
    licence wording is on the Terms page). A `placeholder` demo (built with the offline client)
    says so in a marked paragraph. `teacher_support`: the page has the book's "Teacher
    Support" boxes, which the note explains once.
    """
    from readablestem.pipeline.checked_words import long_date

    esc = html.escape
    authors = ", ".join(page.authors) if page.authors else "OpenStax authors"
    fake = (
        f"<p {PLACEHOLDER_ATTR}><strong>Placeholder output.</strong> This demo was built "
        "with the offline test client: the equations and descriptions below are "
        "placeholders, not real model output.</p>\n"
        if placeholder
        else ""
    )
    teacher = (
        "<p>Boxes headed “Teacher Support” are the book's own notes for teachers, and are kept "
        "as printed.</p>\n"
        if teacher_support
        else ""
    )
    source = (
        "<p>The code is open source: "
        f'<a href="{esc(source_url, quote=True)}">source code on GitHub</a>.</p>\n'
        if source_url
        else ""
    )
    # Descriptive link text (WCAG 2.4.4) instead of raw URLs, and overflow-wrap so nothing
    # in the note can widen the page at 320 CSS px (WCAG 1.4.10).
    return (
        '<aside aria-label="About this demo" class="demo-note" style="border:2px solid #1a4f8b;'
        "padding:0.25em 1em;margin:0 0 1.5em;background:#fff;color:#000;"
        'overflow-wrap:anywhere;">\n'
        + fake
        + '<p class="demo-back"><a href="/">Back to ReadableSTEM</a></p>\n'
        '<details class="demo-about">\n<summary>About this demo</summary>\n'
        "<p><strong>Demo.</strong> ReadableSTEM's output for a PDF print "
        f"of “{esc(page.page_title)}” from <cite>{esc(page.book_title)}</cite> by "
        f"{esc(authors)} (OpenStax, {esc(page.license_short)}), converted on "
        f"{long_date(dt.date.fromisoformat(date))}.</p>\n"
        f"{source}"
        # /demo writes its own links before this one (web/routes/pages.py).
        "<details>\n<summary>Source, license and notes</summary>\n"
        f'<p>Read <a href="{esc(page.page_url, quote=True)}">the original page on '
        "openstax.org</a>. Licensed under "
        f'<a href="{esc(page.license_url, quote=True)}">{esc(page.license_name)}</a> '
        f"({esc(page.license_short)}). Access for free at openstax.org. ReadableSTEM is not "
        "affiliated with or endorsed by OpenStax.</p>\n"
        + teacher
        + "<p>ReadableSTEM assists with accessibility work; it does not replace review.</p>\n"
        "</details>\n</details>\n"
        "</aside>\n"
    )


# The skip link a converted page opens with (`pipeline.navigation.skip_link`, maybe with lang).
_LEAD_SKIP_LINK = re.compile(r'\s*(<a class="skip-link\b[^>]*>[^<]*</a>)')


def _skip_link_first(body: str) -> tuple[str, str]:
    """The page's skip link in a banner landmark, to go before the demo note, and the body
    without it. Behind the note the link was neither the first stop nor in a landmark (WCAG
    2.4.1); it still goes to the same place. ("", body) when the body has none."""
    match = _LEAD_SKIP_LINK.match(body)
    if match is None:
        return "", body
    return f"<header>{match.group(1)}</header>\n", body[match.end() :]


def wrap_demo_html(
    converted_html: str,
    page: Any,
    *,
    date: str,
    source_url: str | None = None,
    placeholder: bool = False,
) -> str:
    """Insert the demo note at the start of <body>, after the page's skip link; wrap a bare
    fragment in a document."""
    note = demo_note_html(
        page,
        date=date,
        source_url=source_url,
        placeholder=placeholder,
        teacher_support="Teacher Support" in converted_html,
    )
    style = f"<style>\n{DEMO_NOTE_CSS}</style>\n"
    match = _BODY_OPEN.search(converted_html)
    if match:
        head_close = _HEAD_CLOSE.search(converted_html, 0, match.start())
        if head_close:  # the note's link colours sit in the head, with the document's own CSS
            converted_html = (
                converted_html[: head_close.start()] + style + converted_html[head_close.start() :]
            )
            match = _BODY_OPEN.search(converted_html)
            assert match is not None
            style = ""
        skip, rest = _skip_link_first(converted_html[match.end() :])
        return converted_html[: match.end()] + "\n" + style + skip + note + rest
    title = html.escape(f"Demo: {page.page_title}")
    skip, rest = _skip_link_first(converted_html)
    return (
        f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>{title}'
        f"</title>{style}</head><body>\n{skip}{note}{rest}\n</body></html>\n"
    )


def build_demo(
    page: Any,
    *,
    settings: Any,
    client: Any,
    out_dir: Path,
    date: str,
    images: Any,
    client_label: str,
    paper: Any = "Letter",
) -> dict:
    """Print the page, convert it, write index.html (with a demo note) and report.json.

    Also writes source.pdf, the exact input, so the demo can show before and after.
    Returns report.json's content.
    """
    from readablestem.cli.demo_page import page_pdf
    from readablestem.core.types import Status
    from readablestem.pipeline import run

    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = page_pdf(page, images, paper=paper)
    (out_dir / "source.pdf").write_bytes(pdf)
    output = run.convert_pdf(pdf, settings=settings, client=client)
    result = output.result
    html = wrap_demo_html(
        result.html,
        page,
        date=date,
        source_url=settings.source_url,
        placeholder=client_label == "fake",
    )
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    not_attempted = sum(
        1
        for f in result.fixes
        if f.status == Status.FAILED and (f.reason or "").startswith("budget")
    )
    report = {
        "demo": {
            "date": date,
            "client": client_label,
            "book_slug": page.book_slug,
            "book_title": page.book_title,
            "page_slug": page.page_slug,
            "page_title": page.page_title,
            "page_url": page.page_url,
            "license_name": page.license_name,
            "license_url": page.license_url,
            "authors": page.authors,
            "pipeline_version": result.pipeline_version,
            "budget_not_attempted": not_attempted,
        },
        "result": result.model_dump(mode="json", exclude={"html"}),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    (out_dir / "report.json").write_text(text, encoding="utf-8")
    return report


def rerender_demo(report_path: Path, pdf_path: Path, html_path: Path) -> dict:
    """Write today's output for a stored result: no page is fetched, no model is asked, and
    nothing is paid. The pictures are cut from the PDF again as a conversion cuts them
    (`pipeline.run.recrop`), the file is written by today's assembler from the stored result
    (`web.review.rerender_html`), the demo note goes in again, and the report keeps
    its result with the checks of the new file. The headings are decided again with today's
    heading step (no model: `pipeline.run.refresh_heading_fixes`). What the models answered
    stays the stored answers; so does the pipeline version the result says it was converted by."""
    from readablestem.cli.demo_page import PageSource
    from readablestem.config import Settings
    from readablestem.core.types import DocumentResult
    from readablestem.pipeline.run import recrop, refresh_heading_fixes
    from readablestem.web.review import rerender_html

    raw = report_path.read_text(encoding="utf-8")
    report = json.loads(raw)
    meta = report["demo"]
    result = DocumentResult.model_validate({**report["result"], "html": ""})
    pdf = pdf_path.read_bytes()
    refreshed = refresh_heading_fixes(result)  # the heading step needs no model
    html = rerender_html(result, recrop(pdf, result.elements))
    page = PageSource(
        book_slug=meta.get("book_slug") or "",
        book_title=meta.get("book_title") or "",
        page_slug=meta.get("page_slug") or "",
        page_title=meta.get("page_title") or "",
        page_url=meta.get("page_url") or "",
        content_url="",
        license_name=meta.get("license_name") or "",
        license_url=meta.get("license_url") or "",
        xhtml="",
        authors=list(meta.get("authors") or []),
    )
    # The note links to the source code (the licence wording is on the Terms page).
    source_url = Settings(_env_file=None).source_url  # type: ignore[call-arg]
    html = wrap_demo_html(html, page, date=meta["date"], source_url=source_url, placeholder=False)
    html_path.write_text(html, encoding="utf-8")
    # The report keeps the stored result as it was written, down to its formatting; only the
    # checks of the file (`html_checks`) are those of the file just written.
    checks = [c.model_dump(mode="json") for c in result.html_checks]
    if refreshed:
        # Only the heading fixes and the review counts follow; every other entry is as stored.
        stored = result.model_dump(mode="json", exclude={"html"})
        report["result"]["fixes"] = [
            new if old["kind"] == "heading" else old
            for old, new in zip(report["result"]["fixes"], stored["fixes"], strict=True)
        ]
        report["result"]["stats"] = stored["stats"]
    if refreshed or report["result"].get("html_checks") != checks:
        report["result"]["html_checks"] = checks
        indented = raw.startswith("{\n")
        text = json.dumps(
            report,
            ensure_ascii=False,
            indent=2 if indented else None,
            separators=None if indented else (",", ":"),
        )
        report_path.write_text(text + ("\n" if raw.endswith("\n") else ""), encoding="utf-8")
    return report


def _cmd_demo_rerender(args: argparse.Namespace) -> int:
    report = rerender_demo(args.report, args.pdf, args.out)
    stats = report["result"]["stats"]
    print(f"{args.report.name}: {stats['pages']} PDF pages, 0 model calls, $0.0000")
    print(f"wrote {_shown(args.out)} and {_shown(args.report)}")
    return 0


def _cmd_demo_build(args: argparse.Namespace) -> int:
    from readablestem.cli import demo_page

    settings = _settings_for(args)
    if isinstance(settings, str):
        return _error(settings)
    made = _make_client(args, settings)
    if isinstance(made, str):
        return _error(made)
    client, label = made
    fetcher = demo_page.HttpFetcher(cache_dir=_default(OPENSTAX_CACHE))
    out_dir = args.out or _default(DEMO_DIR)
    try:
        page = demo_page.find_page(args.book, args.page, fetcher)
        report = build_demo(
            page,
            settings=settings,
            client=client,
            out_dir=out_dir,
            date=args.date,
            images=demo_page.ImageCache(_default(IMAGE_CACHE)),
            client_label=label,
            paper=args.paper,
        )
    except (demo_page.OpenStaxError, demo_page.RenderError) as exc:
        return _error(str(exc))
    stats = report["result"]["stats"]
    print(
        f"demo for {args.book}/{args.page}: {stats['pages']} PDF pages, "
        f"{stats['model_calls']} model calls, ${stats['cost_usd']:.4f}"
    )
    if report["demo"]["budget_not_attempted"]:
        print(
            f"warning: spend cap reached; {report['demo']['budget_not_attempted']} fixes were "
            "not attempted (raise --max-usd)"
        )
    for name in ("index.html", "report.json", "source.pdf"):
        print(f"wrote {_shown(out_dir / name)}")
    return 0


def register(group: argparse._SubParsersAction) -> None:
    """Add `demo` to the top-level subcommands. Called by cli.main.build_parser."""
    demo = group.add_parser("demo", help="precomputed public demo").add_subparsers(
        dest="demo_command", required=True
    )
    build = demo.add_parser("build", help="convert one OpenStax page into the static demo")
    build.add_argument("--page", required=True, help="OpenStax page slug")
    build.add_argument("--book", default="physics")
    _add_spend_args(build)
    build.add_argument("--out", type=Path, help="output dir (default: src/readablestem/web/demo/)")
    build.add_argument("--date", type=_iso_date, default=dt.date.today().isoformat())
    build.add_argument("--paper", choices=["Letter", "A4"], default="Letter")
    build.add_argument(
        "--answers",
        type=Path,
        help="keep the model's answers in this file (eval/answers.py), so building the demo "
        "again asks and pays only for what changed",
    )
    build.set_defaults(func=_cmd_demo_build)
    again = demo.add_parser(
        "rerender",
        help="write today's output for the stored demo (no model, no cost)",
    )
    again.add_argument("report", type=Path, help="the stored result (report.json)")
    again.add_argument("pdf", type=Path, help="the PDF it was converted from")
    again.add_argument("out", type=Path, help="the HTML file to write")
    again.set_defaults(func=_cmd_demo_rerender)

"""Which pages the page reader would take, counted from the conversion's own records ($0).

    env -u ANTHROPIC_API_KEY .venv/bin/python scripts/reader_route_counts.py \\
        --out DIR [--census-files DIR --census-records DIR ...] [--owner DIR] \\
        [--corpus] [--folder NAME=DIR ...] [--hashes]

Every file is converted offline with `feature_page_reader` off: the corpus from its recorded
answers (a request the recording lacks is refused), every other set with the offline fake client.
The rows come from the result: `DocumentResult.page_routes` (the decision, `pipeline.reader_
route`), `page_sizes` (the pages) and the conversion's call facts (step, model, page, recorded
cost). Nothing sent, no key needed. The output under `--out` and the terminal hold codes and
counts only: no page, answer or file text (owner files are numbered `o01`...).

Sets: `--census-files` with `--census-records` (the files the recorded reader answers are of:
every page of each is counted, the recorded pages are told apart); `--owner` (the owner's
acceptance files: counts only, nothing else looked at); `--corpus` (the workflow corpus entries
that can be built on this machine, each in the ways the tests upload it); `--folder NAME=DIR` (any
folder of PDFs, for the realworld parts, counted with the offline fake).

`--hashes` writes only the student HTML's SHA-256 per file (and the element count), so two
releases can be compared byte for byte (part E). `--check-decision` also runs layout alone with the
setting's switch on and says how many pages the decision made before the paragraph joins
(`Layout.reader_routes`) differs from the one recorded on the result.

Counting rules. The corpus is counted once per page: each entry is taken in the one way it is
uploaded with the job's image-pages option (else its first way), and the per-conversion sums over
every way are kept apart (`all_conversions`). A page that is a scan, a handwritten page or a vector
ink page and has no recorded answer has no layout figure to count (layout finds none on a scan):
its figures and close-up calls are the recorded rate, a mean over the 17 recorded pages
(`RECORDED`), with an exact Clopper-Pearson interval on the share of pages with a figure; every
other routed page is priced with layout's figure elements. Both are estimates, and the quote says
so. `scan_with_typed_line` includes a title slide on a photo, which `page_type.image_kind` does not
read (plan 2.1 routes it). The count of R2 pages with no character of the maths class is what it
is, not the 2.1 gap (maths with no evidence at all, in body fonts): a route cannot count a page
that has no evidence. Today's questions that carry a picture are an upper bound on the ones asked
again at the re-record: whether `crop`, `crop_line` or `render_page` drew the picture is not
recorded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import ConversionOptions
from readablestem.eval import corpus
from readablestem.eval.answers import CachedClient, keep_second_check_answers
from readablestem.models.fake import FakeVisionClient
from readablestem.ops import profile
from readablestem.pipeline import layout, reader_route, run
from readablestem.pipeline import options as run_options

MODEL = "claude-sonnet-5-5"
# The plan's per-page and per-figure prices (S0): the v7 read, the overrun retry's upper bound
# (seen on 1 page of 8) and the close-up call (n=13, range 0.0162-0.0380).
READ_USD = 0.0587
RETRY_USD = 0.1155
RETRY_SHARE = 1 / 8
CLOSE_UP_USD = 0.0275
CLOSE_UP_RANGE = (0.0162, 0.0380)
# What the recorded reader answers say of the 17 scanned pages (S1c2, the census's p5 and p6):
# pages, figures drawn, close-up calls made, and pages with at least one figure.
RECORDED = {"pages": 17, "figures": 18, "close_ups": 13, "pages_with_a_figure": 13}
# The routes whose pages have no layout figures to count (layout finds none on a scan, ink or a
# photo): their figures are the recorded rate.
SCAN_LIKE = frozenset(
    {
        reader_route.SCANNED,
        reader_route.SCAN_TYPED_LINE,
        reader_route.HANDWRITTEN,
        reader_route.VECTOR_INK,
    }
)
# Steps asked before the route that are still asked on a page the reader then replaces (the
# fallback "stays as layout read it" needs them).
STILL_MADE = frozenset({"page_math", "page_order", "page_witness"})


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """The exact two-sided (1 - alpha) interval for k successes in n trials: the share p at which
    P(X >= k) is alpha / 2 (lower) and the one at which P(X <= k) is alpha / 2 (upper), each found
    by bisection on a tail that moves one way with p."""
    from math import comb

    def pmf(i: int, p: float) -> float:
        return comb(n, i) * p**i * (1 - p) ** (n - i)

    def bisect(rising: Callable[[float], float], target: float) -> float:
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if rising(mid) < target else (lo, mid)
        return (lo + hi) / 2

    low = 0.0 if k == 0 else bisect(lambda p: sum(pmf(i, p) for i in range(k, n + 1)), alpha / 2)
    # (P(X <= k) falls as p rises: bisect on its complement, which rises)
    high = (
        1.0 if k == n else bisect(lambda p: 1 - sum(pmf(i, p) for i in range(k + 1)), 1 - alpha / 2)
    )
    return low, high


class Tally:
    """A client that counts the requests that carry a picture, by step and model, and passes
    everything else through."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.pictures: Counter[str] = Counter()
        self.questions: Counter[str] = Counter()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _note(self, request: Any) -> None:
        key = f"{request.step}|{request.model}"
        self.questions[key] += 1
        self.pictures[key] += bool(getattr(request, "images", None))

    def run(self, request: Any, schema: Any, **kw: Any) -> Any:
        self._note(request)
        return self._inner.run(request, schema, **kw)

    def run_text(self, request: Any, **kw: Any) -> Any:
        self._note(request)
        return self._inner.run_text(request, **kw)


def facts_of(out: Any) -> list[dict[str, Any]]:
    calls = out.facts.calls if out.facts is not None else []
    return [
        {
            "step": c.step,
            "page": c.page,
            "model": c.model,
            "cost": c.cost_usd,
            "outcome": c.outcome,
        }
        for c in calls
    ]


def decision_before_joins(pdf: bytes, settings: Settings, options: ConversionOptions) -> list[Any]:
    """The pages layout decides on before it joins paragraphs, with the setting's switch on."""
    on = settings.model_copy(update={"feature_page_reader": True, "page_reader_scans": True})
    with run_options.using(options):
        doc = layout.analyze(pdf, max_pages=settings.max_pages_per_job, **run.layout_switches(on))
    return list(doc.reader_routes or [])


def convert(
    pdf: bytes,
    settings: Settings,
    options: ConversionOptions,
    *,
    recorded: Path | None,
    check: bool = False,
) -> dict[str, Any]:
    """One conversion with the setting off; the record of what it routed and called."""
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=50.0), max_usd=50.0, max_calls=100000)
    from readablestem import models

    if recorded is None:
        base: Any = FakeVisionClient(budget=budget)
        client: Any = base
    else:
        base = models.make_vision_client(settings, budget, fake=False)
        client = CachedClient(None, recorded, settings)
        keep_second_check_answers(base, client, offline=True)
    tally = Tally(client)
    try:
        out = run.convert_pdf(pdf, settings=settings, client=tally, options=options, concurrency=2)
    except Exception as exc:  # a file that fails is counted, never printed
        return {"error": type(exc).__name__}
    result = out.result
    record: dict[str, Any] = {
        "pages": len(result.page_sizes),
        "routes": [r.model_dump() for r in getattr(result, "page_routes", [])],
        "kept": len(result.image_only_pages),
        "calls": facts_of(out),
        "pictures": dict(tally.pictures),
        "questions": dict(tally.questions),
        "html_sha256": hashlib.sha256(result.html.encode("utf-8")).hexdigest(),
        "elements": len(result.elements),
    }
    record["recorded"] = recorded is not None
    record["image_pages_option"] = options.image_pages
    if check:
        # (layout alone, the first run: the page math and order passes lay a model's answer over
        # a second run, which the counts of the conversion above came from)
        try:
            before = decision_before_joins(pdf, settings, options)
        except Exception as exc:
            record["decision_check"] = {"error": type(exc).__name__}
        else:
            mine = {
                (r["page"], r["route"], r["reason"], tuple(r.get("also", [])))
                for r in record["routes"]
            }
            theirs = {(r.page, r.route, r.reason, tuple(r.also)) for r in before}
            record["decision_check"] = {"same": mine == theirs, "differ_pages": len(mine ^ theirs)}
    if recorded is not None:
        record["misses"] = client.misses
        record["raised_cap"] = client.raised_cap
        record["hits"] = client.hits
    return record


def base_settings(*, profile_applied: bool) -> Settings:
    base = Settings(  # type: ignore[call-arg]
        _env_file=None,
        env="test",
        model_provider="anthropic",
        feature_image_pages=True,
        page_reader_model=MODEL,
    )
    return profile.load().apply(base) if profile_applied else base


def options_for(settings: Settings, ticked: dict[str, bool]) -> ConversionOptions:
    options = ConversionOptions.from_settings(settings)
    return options.model_copy(
        update={
            "exam_mode": bool(ticked.get("exam")),
            "image_pages": settings.image_pages_for(bool(ticked.get("image_pages"))),
        }
    )


def folder_set(name: str, folder: Path, out: Path, check: bool) -> list[dict[str, Any]]:
    settings = base_settings(profile_applied=False)
    options = ConversionOptions.from_settings(settings).model_copy(update={"image_pages": False})
    rows = []
    for i, path in enumerate(sorted(folder.glob("*.pdf")), 1):
        row = convert(path.read_bytes(), settings, options, recorded=None, check=check)
        rows.append({"set": name, "file": f"{name[:1]}{i:02d}", **row})
        print(f"{name} {i}: {'error ' + row['error'] if 'error' in row else row['pages']} pages")
    return rows


def census_set(files: Path, records: list[Path], out: Path, check: bool) -> list[dict[str, Any]]:
    keys: dict[str, list[int]] = {}
    for folder in records:
        for path in sorted(folder.glob("*.json")):
            key = json.loads(path.read_text(encoding="utf-8")).get("key", "")
            if ":" in key:
                fid, number = key.split(":")
                keys.setdefault(fid, []).append(int(number) - 1)
    settings = base_settings(profile_applied=False)
    options = ConversionOptions.from_settings(settings).model_copy(update={"image_pages": False})
    rows = []
    for fid in sorted(keys):
        row = convert(
            (files / f"{fid}.pdf").read_bytes(), settings, options, recorded=None, check=check
        )
        rows.append({"set": "census", "file": fid, "recorded_pages": sorted(set(keys[fid])), **row})
        print(f"census {fid}: {'error ' + row['error'] if 'error' in row else row['pages']} pages")
    return rows


def corpus_set(out: Path, check: bool) -> list[dict[str, Any]]:
    answers = out / "corpus-answers.jsonl"
    rows = corpus.read_answers() + (
        corpus.read_answers(corpus.KEPT_OUT) if corpus.KEPT_OUT.is_file() else []
    )
    answers.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    settings = base_settings(profile_applied=True)
    settings = settings.model_copy(update={"model_answers_file": answers})
    done = []
    for entry in corpus.load_manifest().values():
        if entry.kind == "public":  # fetched files: not on this machine
            continue
        try:
            pdf = corpus.document(entry)
        except Exception as exc:
            print(f"corpus {entry.id}: not built ({type(exc).__name__})")
            continue
        for n, ticked in enumerate(corpus.uploads(entry.id)):
            row = convert(
                pdf, settings, options_for(settings, ticked), recorded=answers, check=check
            )
            done.append({"set": "corpus", "file": entry.id, "variant": n, **row})
            what = "error " + row["error"] if "error" in row else f"{row['pages']} pages"
            print(f"corpus {entry.id}/{n}: {what}")
    return done


# ------------------------------------------------------------------------------ the tables


def routed(row: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {r["page"]: r for r in row.get("routes", [])}


def once_per_page(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows a page is counted from: the corpus entries are uploaded in several ways and a
    page is counted once, in the way that has the job's image-pages option (else the first)."""
    chosen: list[dict[str, Any]] = []
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        key = (r["set"], r["file"])
        if key not in seen or (
            r.get("image_pages_option") and not seen[key].get("image_pages_option")
        ):
            seen[key] = r
    chosen.extend(seen.values())
    return chosen


def tables(all_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per set: pages, routed by route and reason, not routed, figures on routed pages, the
    pages that turn on the handwriting regions or the safety net today, and today's calls by step
    and model on routed and other pages. Pages are counted once (`once_per_page`)."""
    summary: dict[str, Any] = {}
    for name in sorted({r["set"] for r in all_rows}):
        every = [r for r in all_rows if r["set"] == name and "error" not in r]
        mine = once_per_page(every)
        reasons: Counter[str] = Counter()
        also: Counter[str] = Counter()
        layout_figures = 0
        scan_unrecorded = 0
        scan_recorded = 0
        calls: Counter[str] = Counter()
        cost: Counter[str] = Counter()
        pictures: Counter[str] = Counter()
        misses = 0
        pages = 0
        recorded = all(r.get("recorded") for r in mine)
        decision = Counter[str]()
        for r in mine:
            pages += r["pages"]
            picked = routed(r)
            for number, page in picked.items():
                reasons[page["reason"]] += 1
                for extra in page.get("also", []):
                    also[f"{page['reason']}+{extra}"] += 1
                if page["reason"] in SCAN_LIKE:
                    if r.get("recorded") or number in r.get("recorded_pages", ()):
                        scan_recorded += 1
                    else:
                        scan_unrecorded += 1
                else:
                    layout_figures += page["figures"]
            for c in r["calls"]:
                side = "routed" if c["page"] in picked else "other"
                key = f"{side}|{c['step']}|{c['model']}"
                calls[key] += 1
                cost[key] += c["cost"]
            for key, n in r["pictures"].items():
                pictures[key] += n
            misses += r.get("misses", 0)
        for r in every:
            check = r.get("decision_check")
            if check is not None:
                decision["files_checked"] += 1
                decision["files_differ"] += 0 if check.get("same", False) else 1
                decision["pages_differ"] += check.get("differ_pages", 0)
        by_route: Counter[str] = Counter(reader_route.ROUTES[x] for x in reasons.elements())
        summary[name] = {
            "files": len(mine),
            "files_failed": len([r for r in all_rows if r["set"] == name and "error" in r]),
            "conversions": len(every),
            "pages": pages,
            "routed": sum(reasons.values()),
            "routed_by_route": dict(by_route),
            "routed_by_reason": dict(sorted(reasons.items())),
            "routed_with_a_second_reason": dict(sorted(also.items())),
            "not_routed": pages - sum(reasons.values()),
            "scan_like_pages_recorded": scan_recorded,
            "scan_like_pages_no_recording": scan_unrecorded,
            "layout_figures_on_other_routed_pages": layout_figures,
            # R2 pages whose equations hold no character of the maths class: maths found by the
            # shape of the text (an italic variable with an operator, a script, a formula). This
            # is not the 2.1 gap, which is maths with no evidence at all.
            "r2_pages_with_no_maths_class_character": reasons[reader_route.MATHS_EXPRESSION],
            "turn_on_handwriting_region_or_safety_net_today": reasons[
                reader_route.MIXED_HANDWRITING
            ]
            + reasons[reader_route.MIXED_UNEXPLAINED],
            # costs only where the answers are recorded; the offline fake's are not a price
            "today_calls_by_page_side_step_model": {
                k: {"calls": calls[k], "recorded_usd": round(cost[k], 6) if recorded else None}
                for k in sorted(calls)
            },
            "still_made_on_routed_pages": {
                k: calls[k]
                for k in sorted(calls)
                if k.startswith("routed|") and k.split("|")[1] in STILL_MADE
            },
            # an upper bound on the questions asked again at the re-record: the request carries a
            # picture, and whether `crop`, `crop_line` or `render_page` drew it is not recorded
            "requests_with_a_picture_by_step_model_upper_bound": dict(sorted(pictures.items())),
            "replay_misses": misses,
            "all_conversions": {
                "pages": sum(r["pages"] for r in every),
                "routed": sum(len(r.get("routes", [])) for r in every),
            },
            "decision_before_joins_vs_result": dict(decision) or None,
        }
    return summary


def quote(summary: dict[str, Any]) -> dict[str, Any]:
    """The numbers of part D for the sets a re-record covers, priced with the plan's inputs.
    Figures on a scan-like page with no recording are the recorded rate (an estimate); the
    recorded pages count what their answers hold; every other routed page counts layout's
    figure elements (an estimate too)."""
    low, high = clopper_pearson(RECORDED["pages_with_a_figure"], RECORDED["pages"])
    per_page = RECORDED["figures"] / RECORDED["pages"]
    per_figure_page = RECORDED["figures"] / RECORDED["pages_with_a_figure"]
    calls_per_page = RECORDED["close_ups"] / RECORDED["pages"]
    out: dict[str, Any] = {
        "rate": {
            **RECORDED,
            "figures_per_page": round(per_page, 4),
            "close_up_calls_per_page": round(calls_per_page, 4),
            "share_of_pages_with_a_figure": round(
                RECORDED["pages_with_a_figure"] / RECORDED["pages"], 4
            ),
            "share_exact_95_interval": [round(low, 4), round(high, 4)],
            "note": "an estimate for scanned and handwritten pages with no recording: layout "
            "finds no figure on a scan; scan_with_typed_line includes a title slide on a photo",
        }
    }
    for name, s in summary.items():
        r1 = s["routed_by_route"].get("r1", 0)
        r2 = s["routed_by_route"].get("r2", 0)
        r3 = s["routed_by_route"].get("r3", 0)
        scan = s["scan_like_pages_no_recording"]
        # (a page with recorded answers holds the figures the answers hold: the rate's own pages)
        known = s["scan_like_pages_recorded"]
        base = s["layout_figures_on_other_routed_pages"] + round(known * per_page)
        figures = base + round(scan * per_page)
        figures_low = base + round(scan * low * per_figure_page)
        figures_high = base + round(scan * high * per_figure_page)
        pages = r1 + r2 + r3
        out[name] = {
            "r1_pages": r1,
            "r2_pages": r2,
            "r3_pages": r3,
            "scan_like_pages_with_recorded_answers": s["scan_like_pages_recorded"],
            "scan_like_pages_priced_at_the_recorded_rate": scan,
            "figures_estimate": figures,
            "figures_estimate_interval": [figures_low, figures_high],
            "reads_usd": round(pages * READ_USD, 2),
            "overrun_retry_usd_upper": round(pages * RETRY_SHARE * RETRY_USD, 2),
            "close_ups_usd_estimate": round(figures * CLOSE_UP_USD, 2),
            "close_ups_usd_interval": [
                round(figures_low * CLOSE_UP_USD, 2),
                round(figures_high * CLOSE_UP_USD, 2),
            ],
            "close_ups_usd_range": [round(figures * x, 2) for x in CLOSE_UP_RANGE],
            "estimate": "figures on scanned pages are an estimate from 17 recorded pages",
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--census-files", type=Path)
    ap.add_argument("--census-records", action="append", type=Path, default=[])
    ap.add_argument("--owner", type=Path)
    ap.add_argument("--corpus", action="store_true")
    ap.add_argument("--folder", action="append", default=[], metavar="NAME=DIR")
    ap.add_argument("--hashes", action="store_true")
    ap.add_argument("--check-decision", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    if args.census_files and args.census_records:
        rows += census_set(args.census_files, args.census_records, args.out, args.check_decision)
    if args.owner:
        rows += folder_set("owner", args.owner, args.out, args.check_decision)
    for spec in args.folder:
        name, _, folder = spec.partition("=")
        rows += folder_set(name, Path(folder), args.out, args.check_decision)
    if args.corpus:
        rows += corpus_set(args.out, args.check_decision)
    if args.hashes:
        hashes = {
            f"{r['set']}/{r['file']}/{r.get('variant', 0)}": [
                r.get("html_sha256"),
                r.get("elements"),
            ]
            for r in rows
            if "error" not in r
        }
        (args.out / "hashes.json").write_text(json.dumps(hashes, indent=1), encoding="utf-8")
        print(f"hashes written for {len(hashes)} conversions")
    summary = tables(rows)
    (args.out / "rows.json").write_text(json.dumps(rows), encoding="utf-8")
    (args.out / "counts.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    (args.out / "quote.json").write_text(json.dumps(quote(summary), indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    print(json.dumps(quote(summary), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

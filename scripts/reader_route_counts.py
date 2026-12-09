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
releases can be compared byte for byte (part E).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import ConversionOptions
from readablestem.eval import corpus
from readablestem.eval.answers import CachedClient, keep_second_check_answers
from readablestem.models.fake import FakeVisionClient
from readablestem.ops import profile
from readablestem.pipeline import run

MODEL = "claude-sonnet-5-5"
# The plan's per-page and per-figure prices (S0): the v7 read, the overrun retry's upper bound
# (seen on 1 page of 8) and the close-up call (n=13, range 0.0162-0.0380).
READ_USD = 0.0587
RETRY_USD = 0.1155
RETRY_SHARE = 1 / 8
CLOSE_UP_USD = 0.0275
CLOSE_UP_RANGE = (0.0162, 0.0380)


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


def convert(
    pdf: bytes, settings: Settings, options: ConversionOptions, *, recorded: Path | None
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
    if recorded is not None:
        record["misses"] = client.misses
        record["hits"] = client.hits
    return record


def base_settings(*, profile_applied: bool) -> Settings:
    base = Settings(  # type: ignore[call-arg]
        _env_file=None,
        env="test",
        model_provider="anthropic",
        feature_image_pages=True,
        image_pages_model=MODEL,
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


def folder_set(name: str, folder: Path, out: Path) -> list[dict[str, Any]]:
    settings = base_settings(profile_applied=False)
    options = ConversionOptions.from_settings(settings).model_copy(update={"image_pages": False})
    rows = []
    for i, path in enumerate(sorted(folder.glob("*.pdf")), 1):
        row = convert(path.read_bytes(), settings, options, recorded=None)
        rows.append({"set": name, "file": f"{name[:1]}{i:02d}", **row})
        print(f"{name} {i}: {'error ' + row['error'] if 'error' in row else row['pages']} pages")
    return rows


def census_set(files: Path, records: list[Path], out: Path) -> list[dict[str, Any]]:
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
        row = convert((files / f"{fid}.pdf").read_bytes(), settings, options, recorded=None)
        rows.append({"set": "census", "file": fid, "recorded_pages": sorted(set(keys[fid])), **row})
        print(f"census {fid}: {'error ' + row['error'] if 'error' in row else row['pages']} pages")
    return rows


def corpus_set(out: Path) -> list[dict[str, Any]]:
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
            row = convert(pdf, settings, options_for(settings, ticked), recorded=answers)
            done.append({"set": "corpus", "file": entry.id, "variant": n, **row})
            what = "error " + row["error"] if "error" in row else f"{row['pages']} pages"
            print(f"corpus {entry.id}/{n}: {what}")
    return done


# ------------------------------------------------------------------------------ the tables


def routed(row: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {r["page"]: r for r in row.get("routes", [])}


def tables(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per set: pages, routed by route and reason, not routed, figures on routed pages, the
    maths-evidence gap, the mixed pages, and today's calls by step and model on routed and
    other pages."""
    summary: dict[str, Any] = {}
    for name in sorted({r["set"] for r in rows}):
        mine = [r for r in rows if r["set"] == name and "error" not in r]
        reasons: Counter[str] = Counter()
        figures = Counter[str]()
        calls: Counter[str] = Counter()
        cost: Counter[str] = Counter()
        pictures: Counter[str] = Counter()
        misses = 0
        pages = 0
        recorded = all(r.get("recorded") for r in mine)
        for r in mine:
            pages += r["pages"]
            picked = routed(r)
            for page in picked.values():
                reasons[page["reason"]] += 1
                figures[page["route"]] += page["figures"]
            for c in r["calls"]:
                side = "routed" if c["page"] in picked else "other"
                key = f"{side}|{c['step']}|{c['model']}"
                calls[key] += 1
                cost[key] += c["cost"]
            for key, n in r["pictures"].items():
                pictures[key] += n
            misses += r.get("misses", 0)
        by_route = Counter()
        for reason, n in reasons.items():
            by_route[
                "r1" if reason not in ("typed_maths_font", "typed_maths_body_font") else "r2"
            ] += n
        summary[name] = {
            "files": len(mine),
            "files_failed": len([r for r in rows if r["set"] == name and "error" in r]),
            "pages": pages,
            "routed": sum(reasons.values()),
            "routed_by_route": dict(by_route),
            "routed_by_reason": dict(sorted(reasons.items())),
            "not_routed": pages - sum(reasons.values()),
            "layout_figures_on_routed_pages": dict(figures),
            "maths_evidence_in_body_fonts_only": reasons["typed_maths_body_font"],
            "turn_on_handwriting_region_or_safety_net_today": reasons["mixed_handwriting"]
            + reasons["mixed_unexplained"],
            # costs only where the answers are recorded; the offline fake's are not a price
            "today_calls_by_page_side_step_model": {
                k: {"calls": calls[k], "recorded_usd": round(cost[k], 6) if recorded else None}
                for k in sorted(calls)
            },
            "requests_with_a_picture_by_step_model": dict(sorted(pictures.items())),
            "replay_misses": misses,
        }
    return summary


def quote(summary: dict[str, Any]) -> dict[str, Any]:
    """The numbers of part D for the sets a re-record covers, priced with the plan's inputs."""
    out = {}
    for name, s in summary.items():
        r1 = s["routed_by_route"].get("r1", 0)
        r2 = s["routed_by_route"].get("r2", 0)
        figures = sum(s["layout_figures_on_routed_pages"].values())
        pages = r1 + r2
        out[name] = {
            "r1_pages": r1,
            "r2_pages": r2,
            "figures_on_routed_pages_estimate": figures,
            "reads_usd": round(pages * READ_USD, 2),
            "overrun_retry_usd_upper": round(pages * RETRY_SHARE * RETRY_USD, 2),
            "close_ups_usd": round(figures * CLOSE_UP_USD, 2),
            "close_ups_usd_range": [round(figures * x, 2) for x in CLOSE_UP_RANGE],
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
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    if args.census_files and args.census_records:
        rows += census_set(args.census_files, args.census_records, args.out)
    if args.owner:
        rows += folder_set("owner", args.owner, args.out)
    for spec in args.folder:
        name, _, folder = spec.partition("=")
        rows += folder_set(name, Path(folder), args.out)
    if args.corpus:
        rows += corpus_set(args.out)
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
        return 0
    summary = tables(rows)
    (args.out / "rows.json").write_text(json.dumps(rows), encoding="utf-8")
    (args.out / "counts.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    (args.out / "quote.json").write_text(json.dumps(quote(summary), indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    print(json.dumps(quote(summary), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

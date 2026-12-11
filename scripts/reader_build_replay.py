"""Build the pages the page reader recorded through the product's reader pass, offline ($0).

    env -u ANTHROPIC_API_KEY .venv/bin/python -I scripts/reader_build_replay.py \\
        --answers FILE.jsonl --files DIR --records DIR [--records DIR ...] \\
        [--split DIR] --out DIR

`--answers` is the recorded answers file `scripts/reader_replay.py` wrote (the v7 answers
under the product's keys). `--records` are the prototype's record folders (they name the pages
and the prompt each answer was made with); `--split` holds the record of a page that ran into
its output limit and was read again as two halves (P6's method). Nothing is sent: the pass
runs on a `CachedClient` with no inner client, and a miss comes back refused.

For every v7 record the page is read by `pipeline.page_reader_pass.read_pages` (the product's
code, `feature_page_reader` on) and built into one `image_page.Built`. The split record's two
answers are written under the product's keys for the two half requests (a copy of the answers
file in `--out`; the first file is not touched), so the retry replays as the product asks it.

Counts only go to the terminal: elements by kind per page, what the reader's marks became,
the vocabulary's drops, and the pages that failed. The built pages themselves (elements and
fixes as JSON) are written under `--out`, never into the repository. No answer text or page
text is printed or logged; run it with `-I`. It makes no network call and needs no API key.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

from readablestem.config import Settings
from readablestem.core.types import ModelCall
from readablestem.eval.answers import CachedClient, answer_key
from readablestem.models.question import asked
from readablestem.pipeline import page_reader, page_reader_pass

MODEL = "claude-sonnet-5-5"


def records_of(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def _call(rec: dict[str, Any], *, outcome: str = "ok") -> ModelCall:
    return ModelCall(
        step="page_reader",
        model=MODEL,
        prompt_version=page_reader.PROMPT_VERSION,
        input_tokens=int(rec["in"]),
        output_tokens=int(rec["out"]),
        cost_usd=float(rec["usd"]),
        latency_ms=round(float(rec["seconds"]) * 1000),
        outcome=outcome,  # type: ignore[arg-type]
    )


def write_halves(
    writer: CachedClient, settings: Settings, pdf: bytes, split: dict[str, Any]
) -> tuple[int, list[str]]:
    """The split record's halves under the product's half-request keys. Returns how many were
    written and, per half, whether the product's cut is the prototype's (counts, no text)."""
    number = int(split["key"].split(":")[1])
    written = 0
    notes: list[str] = []
    for half in split["halves"]:
        built = page_reader.build_request(pdf, number - 1, model=MODEL, half=half["name"])
        same_cut = built.offset_y == half["dy"]
        notes.append(
            f"{half['name']}: product offset {built.offset_y} vs recorded {half['dy']} "
            f"({'same cut' if same_cut else 'DIFFERENT cut'}), "
            f"picture {built.picture_size[0]}x{built.picture_size[1]} "
            f"vs recorded {tuple(half['px'])}"
        )
        writer.record(
            answer_key(settings, built.request),
            "page_reader",
            half["text"],
            _call(half),
            asked(settings, built.request, None),
        )
        written += 1
    return written, notes


def figure_counts(fixes: Any, into: Counter[str], costs: list[float] | None = None) -> None:
    """The figure contract's counts over some fixes (numbers only, no text): figures by role,
    those that need something, those whose description is not enough, facts by basis, the
    estimated values still waiting for a reviewer, descriptions with maths and the formulas
    that did not convert."""
    from readablestem.pipeline import figure_details as fd

    for fix in fixes:
        fig = getattr(fix, "figure", None)
        if fig is None:
            continue
        into[f"figures: {fig.role}"] += 1
        into["figures"] += 1
        if fig.crop is not None:  # the close-up call: what became of it, what it cost
            into[f"close-up: {fig.crop.outcome}"] += 1
            into["close-up calls"] += sum(1 for c in fix.calls if not c.shared)
            spent = sum(c.cost_usd for c in fix.calls)
            into["close-up cost usd"] += spent
            if spent and costs is not None:
                costs.append(spent)
            into["close-up picture dpi sent, sum"] += fig.crop.dpi
            into["close-up pictures sent"] += bool(fig.crop.dpi)
        # the reader's own figure: kept beside the shipped one when the call replaced it
        before = fig.first_reading or fig
        into["first readings kept"] += fig.first_reading is not None
        for f in before.facts:
            into[f"facts before the close-up: {f.basis or 'no value'}"] += 1
        into["facts before the close-up"] += len(before.facts)
        into["facts after the close-up"] += len(fig.facts)
        into["figures that need something"] += fig.needs is not None
        into["descriptions not enough"] += not fig.enough
        into["long descriptions"] += bool(fig.long_description)
        into["long descriptions with maths"] += bool(fd.maths_in(fig.long_description))
        into["formulas in descriptions"] += len(fd.maths_in(fig.long_description))
        into["formulas in facts"] += sum(len(fd.maths_in(f.text)) for f in fig.facts)
        into["unconverted formulas"] += fd.unconverted_maths(fig.long_description) + sum(
            fd.unconverted_maths(f.text) for f in fig.facts
        )
        for f in fig.facts:
            into[f"facts: {f.basis or 'no value'}"] += 1
        into["facts with estimated values waiting"] += sum(f.waits for f in fig.facts)
        into["data tables, by basis: " + str(fig.data_basis)] += fig.data_table is not None


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--answers", type=Path, required=True)
    ap.add_argument("--files", type=Path, required=True)
    ap.add_argument("--records", action="append", type=Path, required=True)
    ap.add_argument("--split", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        model_provider="anthropic",
        feature_page_reader=True,
        page_reader_scans=True,  # the replays read scans too
        page_reader_model=MODEL,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    answers = args.out / "answers-with-halves.jsonl"
    shutil.copyfile(args.answers, answers)

    records = [r for folder in args.records for r in records_of(folder)]
    v7 = [r for r in records if r.get("prompt_sha") == page_reader.PROMPT_SHA10]
    print(f"records with the frozen v7 prompt: {len(v7)} of {len(records)}")

    writer = CachedClient(None, answers, settings)
    if args.split is not None:
        for split in records_of(args.split):
            if split.get("prompt_sha") != page_reader.PROMPT_SHA10:
                continue
            pdf = (args.files / f"{split['key'].split(':')[0]}.pdf").read_bytes()
            n, notes = write_halves(writer, settings, pdf, split)
            print(f"split record: {n} half answers written under the product's keys")
            for line in notes:
                print("  " + line)

    client = CachedClient(None, answers, settings)
    kinds: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    failed: Counter[str] = Counter()
    routes: Counter[str] = Counter()
    figures: Counter[str] = Counter()
    costs: list[float] = []
    pages_built = 0
    rows = []
    for rec in v7:
        fid, number = rec["key"].split(":")
        pdf_bytes = (args.files / f"{fid}.pdf").read_bytes()
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        r = doc[int(number) - 1].rect
        box = (float(r.x0), float(r.y0), float(r.x1), float(r.y1))
        doc.close()
        out = page_reader_pass.read_pages(
            client, settings, pdf_bytes, [int(number) - 1], {}, box_default=box, concurrency=1
        )[int(number) - 1]
        label = rec["key"]
        if out.built is None:
            failed[out.reason or "unknown"] += 1
            print(f"{label}: NOT BUILT reason={out.reason} calls={len(out.calls)}")
            continue
        pages_built += 1
        built = out.built
        record = built.record
        routes[record.route] += 1
        kinds.update(record.by_kind)
        totals.update(record.reader)
        unconverted = record.reader.get("unconverted", 0)
        figure_counts(built.fixes.values(), figures, costs)
        decisions = sum(1 for f in built.fixes.values() if f.review == "required")
        print(
            f"{label}: route={record.route} halves={out.halves} calls={len(out.calls)} "
            f"elements={record.blocks} by_kind={record.by_kind} "
            f"decisions_required={decisions} unconverted={unconverted} reader={record.reader}"
        )
        rows.append(
            {
                "key": label,
                "elements": [e.model_dump(mode="json") for e in built.elements],
                "fixes": {k: v.model_dump(mode="json") for k, v in built.fixes.items()},
                "record": record.model_dump(mode="json"),
            }
        )
    (args.out / "built.json").write_text(json.dumps(rows), encoding="utf-8")
    print("--")
    print(f"pages built: {pages_built} of {len(v7)}; not built by reason: {dict(failed) or 'none'}")
    print(f"routes: {dict(routes)}")
    print(f"elements by kind, all pages: {dict(sorted(kinds.items()))}")
    print(f"reader counts, all pages: {dict(sorted(totals.items()))}")
    print(f"figures: {dict(sorted(figures.items()))}")
    print(
        f"close-up cost: n={len(costs)} sum=${sum(costs):.4f} "
        f"per figure={[round(c, 4) for c in costs]}"
    )
    print(
        f"replay: hits {client.hits} (under a lower cap {client.raised_cap}) misses {client.misses}"
    )
    vocab_failed = sum(n for r, n in failed.items() if r.startswith("unparseable"))
    ok = pages_built == len(v7) and totals.get("unconverted", 0) == 0 and vocab_failed == 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

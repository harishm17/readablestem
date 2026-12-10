"""Prove that the page reader's recorded answers replay through the product's request ($0).

    env -u ANTHROPIC_API_KEY .venv/bin/python -I scripts/reader_replay.py \\
        --records DIR [--records DIR ...] --files DIR --prototype DIR --out FILE.jsonl \\
        [--limits-records DIR ...]

Each record is a JSON file made by the prototype (`p4run.py`): `key` ("fNNNN:page", page
1-based), `whole_px`, `text_layer_lines`, `stop`, `in`, `out`, `seconds`, `usd`, `text`,
`prompt_sha`. For every record whose `prompt_sha` is the frozen v7 prompt's, this script:

1. builds the product's request for that page (`pipeline.page_reader.build_request`) and
   checks it against the prototype's, built by importing the prototype's own functions from
   `--prototype` (no API call): the user text byte for byte, the picture's size against the
   record's `whole_px` and against the prototype's picture, the picture's pixels, and the
   text layer's line count against the record's `text_layer_lines`;
2. writes the record's answer text under the product's key into the recorded answers file
   `--out` (the format `eval.answers` reads), with the call's numbers from the record; the
   text is copied and never read, printed or logged;
3. replays every product request through an offline `CachedClient` and counts what it finds.

It prints counts only: pages matched, mismatches by kind, found / total, and (with
`--limits-records`) the output tokens and seconds of the recordings. No answer text and no
page text is ever printed, and no census text is kept in the repository. The census files are
read from this script only, run with `-I`. It makes no network call and needs no API key.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import io
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image

from readablestem.config import Settings
from readablestem.core.types import ModelCall
from readablestem.eval.answers import CachedClient, answer_key
from readablestem.models.question import asked
from readablestem.pipeline import page_reader

MODEL = "claude-sonnet-5-5"


def load_prototype(folder: Path) -> Any:
    """The prototype's module (`p4run`), imported from its folder."""
    sys.path.insert(0, str(folder))
    return importlib.import_module("p4run")


def prototype_user_text(p4run: Any, page: Any, whole: Image.Image) -> tuple[str, int]:
    """The user text the prototype sent for `page` (exam off), and its text layer's line
    count. `p4run.main` builds this inline; the f-string is copied here as it is there."""
    tl = p4run.text_layer(page)
    text = (
        f"Exam option: {'off'}.\n"
        f"Whole-page picture size: {whole.size[0]}x{whole.size[1]} px "
        "(boxes are in these pixels).\n"
        f"<text_layer>\n{tl or '(none: this page has no text layer)'}\n</text_layer>\n"
        "Convert this page."
    )
    return text, tl.count("\n") + 1 if tl else 0


def records_of(folder: Path) -> list[dict[str, Any]]:
    out = []
    for path in sorted(folder.glob("*.json")):
        out.append(json.loads(path.read_text(encoding="utf-8")))
    return out


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)]


def spread(label: str, records: list[dict[str, Any]]) -> None:
    """Output tokens and seconds of `records`: n, median, p95, max, stops at max_tokens."""
    if not records:
        print(f"{label}: no records")
        return
    out = [float(r["out"]) for r in records]
    secs = [float(r["seconds"]) for r in records]
    cut = sum(1 for r in records if r.get("stop") == "max_tokens")
    print(
        f"{label}: n={len(records)} max_tokens_stops={cut} "
        f"out_tokens median={statistics.median(out):.0f} p95={percentile(out, 0.95):.0f} "
        f"max={max(out):.0f} | seconds median={statistics.median(secs):.1f} "
        f"p95={percentile(secs, 0.95):.1f} max={max(secs):.1f}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--records", action="append", type=Path, required=True)
    ap.add_argument("--files", type=Path, required=True, help="the folder of PDFs (fNNNN.pdf)")
    ap.add_argument("--prototype", type=Path, required=True, help="the folder of p4run.py")
    ap.add_argument("--out", type=Path, required=True, help="the recorded answers file to write")
    ap.add_argument("--limits-records", action="append", type=Path, default=[])
    args = ap.parse_args()

    p4run = load_prototype(args.prototype)
    settings = Settings(_env_file=None, model_provider="anthropic")  # type: ignore[call-arg]
    records: list[dict[str, Any]] = []
    for folder in args.records:
        records += records_of(folder)
    v7 = [r for r in records if r.get("prompt_sha") == page_reader.PROMPT_SHA10]
    print(f"records: {len(records)}, with the frozen v7 prompt: {len(v7)}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        args.out.unlink()  # a fresh file: the replay below must come from this run's rows
    writer = CachedClient(None, args.out, settings)

    mismatches: Counter[str] = Counter()
    matched = 0
    requests: list[tuple[str, Any, str]] = []  # key of record, product request, text sha
    for rec in v7:
        fid, number = rec["key"].split(":")
        pdf_path = args.files / f"{fid}.pdf"
        pdf_bytes = pdf_path.read_bytes()
        built = page_reader.build_request(pdf_bytes, int(number) - 1, model=MODEL)

        doc = pymupdf.open(pdf_path)
        page = doc[int(number) - 1]
        whole = p4run.render(page, 200)
        proto_text, proto_lines = prototype_user_text(p4run, page, whole)
        doc.close()

        bad: list[str] = []
        if built.request.context_text != proto_text:
            bad.append("user_text")
        if list(built.picture_size) != list(rec["whole_px"]):
            bad.append("picture_size_vs_record")
        if built.picture_size != whole.size:
            bad.append("picture_size_vs_prototype")
        with Image.open(io.BytesIO(built.request.images[0])) as shown:
            same_pixels = shown.convert("RGB").tobytes() == whole.tobytes()
        if not same_pixels:
            bad.append("pixels")
        if (
            built.text_layer_lines != rec["text_layer_lines"]
            or proto_lines != rec["text_layer_lines"]
        ):
            bad.append("text_layer_lines")
        for kind in bad:
            mismatches[kind] += 1
        matched += not bad

        # The answer, copied under the product's key without being read.
        cut = rec.get("stop") == "max_tokens"
        call = ModelCall(
            step="page_reader",
            model=MODEL,
            prompt_version=page_reader.PROMPT_VERSION,
            input_tokens=int(rec["in"]),
            output_tokens=int(rec["out"]),
            cost_usd=float(rec["usd"]),
            latency_ms=round(float(rec["seconds"]) * 1000),
            outcome="cut_off" if cut else "ok",
        )
        parts = asked(settings, built.request, None)
        key = answer_key(settings, built.request)
        writer.record(key, "page_reader", rec["text"], call, parts)
        requests.append(
            (rec["key"], built.request, hashlib.sha256(rec["text"].encode()).hexdigest())
        )

    print(f"pages checked: {len(v7)}  fully matching the prototype's request: {matched}")
    print(f"mismatches by kind: {dict(mismatches) or 'none'}")
    keys = [answer_key(settings, r) for _, r, _ in requests]
    print(f"distinct product keys: {len(set(keys))} of {len(keys)}")

    replay = CachedClient(None, args.out, settings)
    found = same_text = 0
    outcomes: Counter[str] = Counter()
    for _, request, text_sha in requests:
        text, call = replay.run_text(request)
        outcomes[call.outcome] += 1
        if text is not None:
            found += 1
            same_text += hashlib.sha256(text.encode()).hexdigest() == text_sha
    print(
        f"replay: found {found} / {len(requests)}  identical text {same_text}  "
        f"outcomes {dict(outcomes)}  hits {replay.hits} "
        f"(under a lower cap {replay.raised_cap}) misses {replay.misses}"
    )

    if args.limits_records:
        print("-- output and time, from the recordings (numbers only) --")
        spread("v7 (A-v7 runs)", v7)
        for folder in args.limits_records:
            spread(f"{folder.parent.parent.name}/{folder.name}", records_of(folder))
    return 0 if matched == len(v7) and found == len(requests) else 1


if __name__ == "__main__":
    raise SystemExit(main())

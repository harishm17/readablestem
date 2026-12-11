"""Prove that the recorded figure close-up calls replay through the product's request ($0).

    env -u ANTHROPIC_API_KEY .venv/bin/python -I scripts/reader_figure_replay.py \\
        --answers FILE.jsonl --files DIR --records DIR [--records DIR ...] \\
        --crops DIR [--crops DIR ...] [--split DIR] --prototype DIR --out FILE.jsonl

`--answers` is the page reader's recorded answers file with the split page's halves under the
product's keys (`scripts/reader_build_replay.py` writes it as `answers-with-halves.jsonl`);
`--records` are the prototype's page answers (the v7 ones are replayed); `--crops` are the
prototype's close-up records (`p5fig.py`: per page, `calls[i]` for the i-th figure of the page
answer, each with `box`, `crop_px`, `dpi`, `prompt_sha`, `stop`, `in`, `out`, `usd`, `text`,
or a `skip`).

For every v7 page the product reads it through `pipeline.page_reader_pass.read_pages` (the
reader's answers come from `--answers`; every close-up request is captured, not sent). Each
captured request is checked against what the prototype sent for the same figure, built by
importing the prototype's own functions from `--prototype` (no API call): the prompt's sha, the
user text byte for byte, the crop's size and dpi against the record's and against the
prototype's `crop_image`, and the crop's pixels. A request that matches has its recorded
answer written under the product's key into the file `--out` (a copy of `--answers` with the
close-up answers added); the answer text is copied and never read, printed or logged.

It prints counts only: figures checked, mismatches by kind, found / total on replay, and how the
product's figures and the records line up (a figure with no record, a record with no figure, a
page with no record). The census files are read from this script only, run with `-I`. It makes
no network call and needs no API key.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import io
import json
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image

from readablestem.config import Settings
from readablestem.core.types import ModelCall
from readablestem.eval.answers import CachedClient, answer_key
from readablestem.models.base import VisionRequest
from readablestem.models.question import asked
from readablestem.pipeline import page_reader, page_reader_figures, page_reader_pass

MODEL = "claude-sonnet-5-5"


class Capture:
    """The reader's answers from the recorded file; every close-up request is kept and refused
    (the figure then stands as the reader wrote it: this pass only reads the requests)."""

    def __init__(self, inner: CachedClient) -> None:
        self.inner = inner
        self.figure_requests: list[VisionRequest] = []

    def run_text(
        self, request: VisionRequest, *, is_fallback: bool = False
    ) -> tuple[str | None, ModelCall]:
        if request.step != page_reader_figures.STEP:
            return self.inner.run_text(request, is_fallback=is_fallback)
        self.figure_requests.append(request)
        call = ModelCall(
            step=request.step,
            model=request.model,
            prompt_version=request.prompt_version,
            outcome="refused",
        )
        return None, call


def records_of(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def prototype_user_text(draft: str) -> str:
    """The user text the prototype sent with a close-up (exam off); `p5fig.main` builds this
    inline and the f-string is copied here as it is there."""
    return f"Exam option: {'off'}.\n<draft>\n{draft}\n</draft>\nCheck and complete this figure."


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--answers", type=Path, required=True)
    ap.add_argument("--files", type=Path, required=True)
    ap.add_argument("--records", action="append", type=Path, required=True)
    ap.add_argument("--crops", action="append", type=Path, required=True)
    ap.add_argument("--prototype", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    sys.path.insert(0, str(args.prototype))
    p5fig = importlib.import_module("p5fig")
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        model_provider="anthropic",
        feature_page_reader=True,
        page_reader_scans=True,  # the replays read scans too
        page_reader_model=MODEL,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.answers, args.out)
    writer = CachedClient(None, args.out, settings)

    records = [r for folder in args.records for r in records_of(folder)]
    v7 = [r for r in records if r.get("prompt_sha") == page_reader.PROMPT_SHA10]
    crops = {r["key"]: r for folder in args.crops for r in records_of(folder)}
    print(f"page records with the frozen v7 prompt: {len(v7)}; close-up records: {len(crops)}")
    sha = hashlib.sha256(p5fig.FIGURE_SYSTEM.encode()).hexdigest()[:10]
    print(
        f"prompt: prototype sha {sha}, product sha "
        f"{hashlib.sha256(page_reader_figures.PROMPT.text.encode()).hexdigest()[:10]}, "
        f"expected {page_reader_figures.PROMPT_SHA10}"
    )

    mismatches: Counter[str] = Counter()
    line_up: Counter[str] = Counter()
    checked = matched = 0
    written: list[tuple[VisionRequest, str]] = []
    for rec in v7:
        key = rec["key"]
        fid, number = key.split(":")
        pdf_path = args.files / f"{fid}.pdf"
        pdf_bytes = pdf_path.read_bytes()
        with pymupdf.open(pdf_path) as sized:
            r = sized[int(number) - 1].rect
        capture = Capture(CachedClient(None, args.out, settings))
        out = page_reader_pass.read_pages(
            capture,  # type: ignore[arg-type]
            settings,
            pdf_bytes,
            [int(number) - 1],
            {},
            box_default=(float(r.x0), float(r.y0), float(r.x1), float(r.y1)),
            concurrency=1,
        )[int(number) - 1]
        built = out.built
        if built is None:
            line_up["pages not built"] += 1
            continue
        ours = [
            fix.figure.crop.outcome
            for e in built.elements
            for fix in [built.fixes.get(e.id)]
            if fix is not None and fix.figure is not None and fix.figure.crop is not None
        ]
        line_up["product figures"] += len(ours)
        sent = [o for o in ours if o not in {"decoration", "no_box", "unaligned"}]
        if len(sent) != len(capture.figure_requests):
            mismatches["requests_vs_figures"] += 1
        crop_rec = crops.get(key)
        if crop_rec is None:
            line_up["pages with no close-up record"] += 1
            line_up["figures with no record"] += len(ours)
            continue
        line_up["pages with a close-up record"] += 1
        calls = crop_rec["calls"]
        line_up["record entries"] += len(calls)
        line_up["record calls"] += sum(1 for c in calls if "skip" not in c)
        if len(calls) != len(ours):
            line_up["pages whose figure count differs from the record's"] += 1
        line_up["figures with no record"] += max(0, len(ours) - len(calls))
        line_up["records with no figure"] += max(0, len(calls) - len(ours))
        doc = pymupdf.open(pdf_path)  # opened after the product's read, as the prototype does
        page = doc[int(number) - 1]
        src = rec
        html = p5fig.HTML.search(src["text"])
        page_html = html.group(1) if html else ""
        drafts = p5fig.FIG.findall(page_html)
        requests = iter(capture.figure_requests)
        for i, (outcome, call) in enumerate(zip(ours, calls, strict=False)):
            if "skip" in call:
                want = "decoration" if call["skip"] == "decoration" else "no_box"
                if outcome != want:
                    mismatches[f"skip_kind:{want}"] += 1
                else:
                    line_up["skips agree"] += 1
                continue
            if outcome in {"decoration", "no_box", "unaligned"}:
                mismatches["call_not_made"] += 1
                continue
            request = next(requests, None)
            if request is None:
                mismatches["no_request"] += 1
                continue
            checked += 1
            bad: list[str] = []
            if hashlib.sha256(request.instructions.encode()).hexdigest()[:10] != sha:
                bad.append("prompt_sha")
            if call.get("prompt_sha") != sha:
                bad.append("record_prompt_sha")
            draft = drafts[i] if i < len(drafts) else ""
            if request.context_text != prototype_user_text(draft):
                bad.append("user_text")
            if request.lead_in != "The close-up of the figure:":
                bad.append("lead_in")
            box = tuple(map(int, p5fig.BOX.search(draft.split(">", 1)[0]).groups()))  # type: ignore[union-attr]
            # the product draws a close-up with MuPDF's caches empty
            pymupdf.TOOLS.store_shrink(100)
            pymupdf.TOOLS.glyph_cache_empty()
            proto_im, _, proto_dpi = p5fig.crop_image(page, src["whole_px"], box)
            with Image.open(io.BytesIO(request.images[0])) as shown:
                size = shown.size
                same_pixels = shown.convert("RGB").tobytes() == proto_im.tobytes()
            if list(size) != list(call["crop_px"]):
                bad.append("crop_size_vs_record")
            if size != proto_im.size:
                bad.append("crop_size_vs_prototype")
            if not same_pixels:
                bad.append("pixels")
            if round(proto_dpi) != call["dpi"]:
                bad.append("dpi_vs_record")
            if (
                request.max_output_tokens != p5fig.MAX_TOKENS
                or request.effort != "high"
                or request.model != MODEL
            ):
                bad.append("call_settings")
            for kind in bad:
                mismatches[kind] += 1
            matched += not bad
            if bad:
                continue
            cut = call.get("stop") == "max_tokens"
            recorded = ModelCall(
                step=page_reader_figures.STEP,
                model=MODEL,
                prompt_version=page_reader_figures.PROMPT_VERSION,
                input_tokens=int(call["in"]),
                output_tokens=int(call["out"]),
                cost_usd=float(call["usd"]),
                latency_ms=round(float(call["seconds"]) * 1000),
                outcome="cut_off" if cut else "ok",
            )
            writer.record(
                answer_key(settings, request),
                page_reader_figures.STEP,
                call["text"],
                recorded,
                asked(settings, request, None),
            )
            written.append((request, hashlib.sha256(call["text"].encode()).hexdigest()))
        doc.close()

    print(f"close-up requests checked: {checked}  fully matching the prototype's: {matched}")
    print(f"mismatches by kind: {dict(mismatches) or 'none'}")
    print(f"line-up: {dict(sorted(line_up.items()))}")
    keys = [answer_key(settings, r) for r, _ in written]
    print(f"distinct product keys: {len(set(keys))} of {len(keys)}")
    replay = CachedClient(None, args.out, settings)
    found = same = 0
    outcomes: Counter[str] = Counter()
    for request, text_sha in written:
        text, call = replay.run_text(request)
        outcomes[call.outcome] += 1
        if text is not None:
            found += 1
            same += hashlib.sha256(text.encode()).hexdigest() == text_sha
    print(
        f"replay: found {found} / {len(written)}  identical text {same}  "
        f"outcomes {dict(outcomes)}  hits {replay.hits} "
        f"(under a lower cap {replay.raised_cap}) misses {replay.misses}"
    )
    return 0 if matched == checked and found == len(written) and not mismatches else 1


if __name__ == "__main__":
    pymupdf.TOOLS.mupdf_display_errors(False)
    raise SystemExit(main())

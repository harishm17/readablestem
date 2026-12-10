"""The algorithm blocks layout finds, counted by file ($0, no model, no network).

    env -u ANTHROPIC_API_KEY .venv/bin/python -I scripts/layout_algorithm_counts.py \\
        --out FILE.json [--census DIR] [--corpus] [--workers 3]

Each PDF is read by `layout.analyze` with the production switches (`run.layout_switches` under
the production profile), and the elements that carry `code_kind == "algorithm"` are counted:
blocks, the lines in them, and the pages they stand on. For every block layout accepts, the
detector's own evidence is recorded (`blocks._is_algorithm`: a caption or not, steps, steps that
begin with a step word, numbered steps, a step that closes a block, one step set inside another,
the distinct left edges), so a block that is no algorithm can be told by its evidence and not by
reading its text. Also, per file, a hash over every element (page, kind, SHA-256 of its text), so
two releases can be compared on the files that have no algorithm.

The terminal and the output file hold counts, codes and hashes only: no page text.
`--compare BEFORE.json AFTER.json` prints the change by file id instead of running anything.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import signal
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

FILE_SECONDS = 900


def _evidence_hook(log: list[dict[str, Any]]) -> None:
    """Record the evidence of each block `_is_algorithm` accepts, in the order it is asked."""
    from readablestem.pipeline.layout import blocks

    ask = blocks._is_algorithm

    def asking(steps: Any, edges: Any) -> bool:
        found = ask(steps, edges)
        if found:
            rows = [r for r in steps.rows if id(r) not in steps.wraps and id(r) not in steps.pieces]
            every = [(r, steps.number(r)) for r in rows]
            texts = [(r, n) for r, n in every if r.kind == "text" and not blocks._is_lone(r, n)]
            log.append(
                {
                    "caption": steps.caption is not None,
                    "steps": len(rows),
                    "words": sum(blocks._STEP_WORD.match(r.clean) is not None for r, _ in texts),
                    "numbered": sum(n is not None for _, n in every),
                    "closing": any(
                        blocks._CLOSER.fullmatch(blocks._step_text(r, n)) for r, n in texts
                    ),
                    "nested": blocks._nested(steps, texts),
                    "edges": len({round(r.x0 / (0.5 * r.size)) for r in rows}),
                }
            )
        return found

    blocks._is_algorithm = asking  # type: ignore[assignment]


def _settings() -> Any:
    from readablestem.config import Settings
    from readablestem.ops import profile

    base = Settings(  # type: ignore[call-arg]
        _env_file=None, env="test", model_provider="anthropic", feature_image_pages=True
    )
    return profile.load().apply(base)


def _sha(text: str) -> str:
    """A hash of text that may hold a lone surrogate (a PDF's text layer can)."""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _timeout(_signal: int, _frame: Any) -> None:
    raise TimeoutError


def one(job: tuple[str, str, bytes | None]) -> dict[str, Any]:
    """One file: the algorithm elements of `layout.analyze` and a hash of all its elements."""
    name, path, data = job
    from readablestem.core.types import ConversionOptions
    from readablestem.pipeline import layout, run
    from readablestem.pipeline import options as run_options

    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(FILE_SECONDS)
    evidence: list[dict[str, Any]] = []
    _evidence_hook(evidence)
    try:
        pdf = data if data is not None else Path(path).read_bytes()
        settings = _settings()
        options = ConversionOptions.from_settings(settings).model_copy(
            update={"image_pages": settings.image_pages_for(True)}
        )
        with run_options.using(options):
            lay = layout.analyze(
                pdf, max_pages=settings.max_pages_per_job, **run.layout_switches(settings)
            )
    except Exception as exc:  # a file that fails is counted, never printed
        return {"file": name, "error": type(exc).__name__}
    finally:
        signal.alarm(0)
    blocks = []
    digest = hashlib.sha256()
    for e in lay.elements:
        text = getattr(e, "text", "") or ""
        digest.update(f"{e.page}|{e.kind.value}|{_sha(text)}\n".encode())
        if getattr(e, "code_kind", None) == "algorithm":
            lines = [x for x in text.split("\n") if x.strip()]
            blocks.append({"page": e.page, "lines": len(lines)})
    return {
        "file": name,
        "elements": len(lay.elements),
        "elements_sha256": digest.hexdigest(),
        "blocks": blocks,
        "evidence": evidence,
    }


def jobs(census: Path | None, corpus_on: bool) -> list[tuple[str, str, bytes | None]]:
    out: list[tuple[str, str, bytes | None]] = []
    if census is not None:
        out += [(p.stem, str(p), None) for p in sorted(census.glob("f*.pdf"))]
    if corpus_on:
        from readablestem.eval import corpus

        for entry in corpus.load_manifest().values():
            if entry.kind == "public":
                continue
            try:
                out.append((f"corpus:{entry.id}", "", corpus.document(entry)))
            except Exception:
                print(f"corpus {entry.id}: not built")
    return out


def compare(before: Path, after: Path) -> None:
    a = {r["file"]: r for r in json.loads(before.read_text())["files"]}
    b = {r["file"]: r for r in json.loads(after.read_text())["files"]}
    total = {"blocks_before": 0, "blocks_after": 0, "lines_before": 0, "lines_after": 0}
    changed = same_algo_free = 0
    for name in sorted(a):
        ra, rb = a[name], b.get(name, {})
        if "error" in ra or "error" in rb:
            print(f"{name}: error before={ra.get('error')} after={rb.get('error')}")
            continue
        ba = {x["page"]: [] for x in ra["blocks"]}
        for x in ra["blocks"]:
            ba[x["page"]].append(x["lines"])
        bb = {x["page"]: [] for x in rb["blocks"]}
        for x in rb["blocks"]:
            bb[x["page"]].append(x["lines"])
        total["blocks_before"] += len(ra["blocks"])
        total["blocks_after"] += len(rb["blocks"])
        total["lines_before"] += sum(x["lines"] for x in ra["blocks"])
        total["lines_after"] += sum(x["lines"] for x in rb["blocks"])
        if ra["elements_sha256"] == rb["elements_sha256"]:
            same_algo_free += not ra["blocks"]
            continue
        changed += 1
        print(
            f"{name}: blocks {len(ra['blocks'])}->{len(rb['blocks'])}, "
            f"lines {sum(x['lines'] for x in ra['blocks'])}->"
            f"{sum(x['lines'] for x in rb['blocks'])}, "
            f"by page before {dict(sorted(ba.items()))} after {dict(sorted(bb.items()))}"
        )
    print(total, "files changed:", changed, "algorithm-free files unchanged:", same_algo_free)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    ap.add_argument("--census", type=Path)
    ap.add_argument("--corpus", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--compare", nargs=2, type=Path)
    args = ap.parse_args()
    if args.compare:
        compare(*args.compare)
        return 0
    work = jobs(args.census, args.corpus)
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for row in pool.map(one, work, chunksize=1):
            rows.append(row)
            if "error" in row:
                print(f"{row['file']}: error {row['error']}", flush=True)
    args.out.write_text(json.dumps({"files": rows}, indent=1), encoding="utf-8")
    found = sum(len(r.get("blocks", [])) for r in rows)
    lines = sum(x["lines"] for r in rows for x in r.get("blocks", []))
    print(f"{len(rows)} files, {found} algorithm blocks, {lines} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Check that every glyph of a document's text layer is accounted for by layout.

    uv run python scripts/glyph_ownership.py run OUT_DIR [--extra DIR ...] [--jobs N]
    uv run python scripts/glyph_ownership.py report OUT_DIR

A glyph is one inked character of a page (`rows.number_glyphs`; docs/layout.md "Glyph
ownership"). `run` calls `layout.analyze` (no model call) on the PDFs `scripts/layout_identity.py`
covers (the repository's fixtures and development material, never the sealed or held-out parts)
plus those under `--extra` (`--extra-only`: those alone), and writes one JSON file per PDF: for
each page with a text layer the glyph count and how many glyphs are

  held once      in the ranges of exactly one element,
  held twice     in the ranges of two or more elements (listed by the kinds of the elements),
  left out       on the page's record (`DocumentResult.page_glyphs`) for a reason (by reason),
  unknown        in no element and on no record (listed by where they sit: the kind of the
                 element whose box holds the glyph, or none).

A glyph both held and recorded as left out counts as held (and is listed in `both`). `report`
prints one table row per file and the totals, with the unknown and doubly held glyphs by cause.
The glyphs held twice are reported, not fixed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_identity import label, repository_pdfs

LISTED = 40  # unknown glyphs listed per file, at most


def check(path: str, pages: list[int] | None = None) -> dict[str, Any]:
    """The accounting of one PDF's glyphs, as plain data (`pages`: 0-based, all by default)."""
    import pymupdf

    from readablestem.pipeline import layout
    from readablestem.pipeline.layout.rows import raw_glyphs

    data = Path(path).read_bytes()
    try:
        result = layout.analyze(data, pages=pages)
    except layout.LayoutError as exc:
        return {"error": exc.code}
    holders: dict[int, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    kinds: dict[str, str] = {}
    boxes: dict[int, list[tuple[str, tuple[float, float, float, float]]]] = defaultdict(list)
    for element in result.elements:
        kinds[element.id] = str(getattr(element.kind, "value", element.kind))
        if element.display == "inline":
            kinds[element.id] += ":inline"
        boxes[element.page].append((kinds[element.id], tuple(element.bbox)))
        for page, first, stop in element.owned_glyphs:
            for gid in range(first, stop):
                holders[page][gid].append(element.id)
    pages: dict[str, Any] = {}
    doc = pymupdf.open(stream=data, filetype="pdf")
    for number, ledger in sorted(result.glyphs.items()):
        lost: dict[int, str] = {}
        for reason, ids in ledger.lost.items():
            for gid in ids:
                lost[gid] = reason
        held = holders.get(number, {})
        once = twice = left = both = 0
        pairs: Counter[str] = Counter()
        reasons: Counter[str] = Counter()
        unknown: list[int] = []
        for gid in range(ledger.total):
            owners = held.get(gid, [])
            if len(owners) == 1:
                once += 1
            elif len(owners) > 1:
                twice += 1
                pairs["+".join(sorted(kinds[o] for o in owners))] += 1
            elif gid in lost:
                left += 1
                reasons[lost[gid]] += 1
            else:
                unknown.append(gid)
            if owners and gid in lost:
                both += 1
        beyond = [g for g in held if g >= ledger.total]
        record: dict[str, Any] = {
            "glyphs": ledger.total,
            "once": once,
            "twice": twice,
            "left_out": left,
            "reasons": dict(reasons),
            "pairs": dict(pairs),
            "unknown": len(unknown),
            "both": both,
            "out_of_range": len(beyond),
        }
        if unknown:
            blocks, _ = raw_glyphs(doc[number])
            where: dict[int, tuple[str, tuple[float, ...]]] = {}
            wanted = set(unknown)
            for block in blocks:
                if block.get("type") != 0:
                    continue
                for line in block["lines"]:
                    for span in line["spans"]:
                        for ch in span["chars"]:
                            if ch.get("gid", -1) in wanted:
                                where[ch["gid"]] = (ch["c"], tuple(ch["bbox"]))
            listed = []
            causes: Counter[str] = Counter()
            for gid in unknown:
                char, box = where.get(gid, ("?", (0.0, 0.0, 0.0, 0.0)))
                inside = [
                    k
                    for k, b in boxes.get(number, ())
                    if b[0] - 1 <= (box[0] + box[2]) / 2 <= b[2] + 1
                    and b[1] - 1 <= (box[1] + box[3]) / 2 <= b[3] + 1
                ]
                cause = "inside:" + "/".join(sorted(set(inside))) if inside else "outside"
                causes[cause] += 1
                if len(listed) < LISTED:
                    listed.append([gid, char, [round(v, 1) for v in box], cause])
            record["unknown_by_cause"] = dict(causes)
            record["unknown_listed"] = listed
        pages[str(number)] = record
    doc.close()
    return {
        "pages": pages,
        "kept_pages": sorted(result.kept_pages),
        "page_count": result.page_count,
    }


def run(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pdfs = [] if args.extra_only else repository_pdfs()
    for extra in args.extra or []:
        pdfs += sorted(Path(extra).rglob("*.pdf"))
    names = {label(p): p for p in pdfs}
    print(f"{len(names)} PDFs -> {out}", flush=True)
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(check, str(p)): name for name, p in names.items()}
        for done in as_completed(futures):
            name = futures[done]
            try:
                data = done.result()
            except Exception as exc:  # a crash is a finding, recorded and shown
                data = {"crash": f"{type(exc).__name__}: {exc}"}
            (out / (name.replace("/", "__") + ".json")).write_text(
                json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False)
            )
            print(f"  {name}", flush=True)
    return 0


def report(args: argparse.Namespace) -> int:
    total: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    pairs: Counter[str] = Counter()
    causes: Counter[str] = Counter()
    rows = []
    for path in sorted(Path(args.out).glob("*.json")):
        data = json.loads(path.read_text())
        if "pages" not in data:
            rows.append((path.stem, None, data.get("error") or data.get("crash")))
            continue
        mine: Counter[str] = Counter()
        for page in data["pages"].values():
            for key in ("glyphs", "once", "twice", "left_out", "unknown", "both", "out_of_range"):
                mine[key] += page[key]
            reasons.update(page["reasons"])
            pairs.update(page["pairs"])
            causes.update(page.get("unknown_by_cause", {}))
        total.update(mine)
        rows.append((path.stem, mine, None))
    print(f"{'file':60} {'glyphs':>8} {'once':>8} {'twice':>6} {'left':>7} {'unknown':>7}")
    for name, mine, note in rows:
        if mine is None:
            print(f"{name[:60]:60} ({note})")
        else:
            print(
                f"{name[-60:]:60} {mine['glyphs']:>8} {mine['once']:>8} {mine['twice']:>6} "
                f"{mine['left_out']:>7} {mine['unknown']:>7}"
            )
    n = max(1, total["glyphs"])
    print(
        f"\ntotal {total['glyphs']} glyphs: held once {total['once']} "
        f"({100 * total['once'] / n:.2f}%), held twice+ {total['twice']} "
        f"({100 * total['twice'] / n:.2f}%), left out {total['left_out']} "
        f"({100 * total['left_out'] / n:.2f}%), unknown {total['unknown']} "
        f"({100 * total['unknown'] / n:.2f}%); held and left out {total['both']}; "
        f"ids beyond the page's count {total['out_of_range']}"
    )
    print("left out by reason:", dict(reasons.most_common()))
    print("held twice by elements:", dict(pairs.most_common()))
    print("unknown by cause:", dict(causes.most_common()))
    return 1 if total["unknown"] or total["out_of_range"] else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run")
    one.add_argument("out")
    one.add_argument("--extra", action="append", help="another directory of PDFs")
    one.add_argument("--jobs", type=int, default=2)
    one.add_argument("--extra-only", action="store_true", help="only the --extra directories")
    one.set_defaults(run=run)
    rep = sub.add_parser("report")
    rep.add_argument("out")
    rep.set_defaults(run=report)
    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())

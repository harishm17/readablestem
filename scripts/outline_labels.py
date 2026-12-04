"""Labels for outlined maths (wave 14, step 2): the label procedure, run on a set, and the private
label set.

    uv run python scripts/outline_labels.py probe --elements ELEMENTS.json --pdfs DIR --sections
    DIR --out OUT.json uv run python scripts/outline_labels.py select [--root DIR]
    uv run python scripts/outline_labels.py fetch  [--root DIR]
    uv run python scripts/outline_labels.py label  --outlined PAGES.json [--root DIR]

`probe` runs the three parts of the label procedure (`eval/outline_labels.py`: extraction,
alignment, comparison) on a development set: documents (PDF excerpts of OpenStax books), the web
sections they were cut from (`sections.json`: `sections[].content` is the XHTML with MathML) and
the elements' characters in the format of `load_elements`. It prints counts. The report it writes
holds characters of the books and stays out of the repository.

`select`, `fetch` and `label` make the label set: OpenStax chapters that no development set has,
CC BY-NC-SA 4.0, so a private measurement. The PDFs, web pages and labels stay under ROOT (default
~/.cache/readablestem/wave14-labels, outside the repository); the repository gets
`data/outline-labels/registry.json` (book and chapter ids, the pinned archive version, the PDF's
edition and SHA-256, the label file's SHA-256 and counts) and the code. Nothing here reads a file
whose name says held-out or sealed: `select` reads the used-section registries only to skip, and
prints how many it skipped, never which.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

from readablestem.eval import outline_labels as L

REPO = Path(__file__).resolve().parent.parent
ROOT = Path.home() / ".cache" / "readablestem" / "wave14-labels"
REGISTRY = REPO / "data" / "outline-labels" / "registry.json"
SEED = "wave14-labels|1404"
_WORD = re.compile(r"[a-z0-9]+")
COVERED = 0.8


def pdf_page_words(path: Path) -> list[list[str]]:
    """The text-layer words of every page of a PDF, lower-case `[a-z0-9]+`."""
    with pymupdf.open(path) as doc:
        return [_WORD.findall(page.get_text().lower()) for page in doc]


def dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ======================================================================================= probe


def run_document(name: str, elements: list[L.ElementChars], pdf: Path, sections_file: Path) -> dict:
    """The label procedure on one document. The sections the PDF's pages belong to are laid end to
    end in book order (a page may hold the end of one section and the start of the next), their
    formulas aligned to the elements in one pass."""
    meta = json.loads(sections_file.read_text(encoding="utf-8"))
    formulas: dict[str, list[L.Formula]] = {}
    positions: dict[str, list[int]] = {}
    stream: dict[str, list[str]] = {}
    for sec in meta["sections"]:
        formulas[sec["slug"]] = L.extract_formulas(sec["content"])
        stream[sec["slug"]], positions[sec["slug"]] = L.prose_stream(sec["content"])
    spans = L.locate_pages(pdf_page_words(pdf), stream)
    order = L.section_order(spans, list(stream))
    flat: list[L.Formula] = []
    home: list[tuple[str, int]] = []  # (section, index in the section) of each flat formula
    for slug in order:
        flat += formulas[slug]
        home += [(slug, f.index) for f in formulas[slug]]
    inside = [e for e in elements if e.page in spans]
    windows = L.page_windows(inside, spans, positions, order)
    alignment = L.align(flat, inside, windows)
    pairs = []
    pairs_raw = []
    for pair in alignment.pairs:
        fs = [flat[i] for i in pair.formulas]
        es = [inside[j] for j in pair.elements]
        pairs_raw.append((fs, es))
        cmp = L.compare(fs, es)
        pairs.append(
            {
                "formulas": [list(home[i]) for i in pair.formulas],
                "elements": [e.id for e in es],
                "pages": sorted({e.page for e in es}),
                "similarity": pair.similarity,
                "same": cmp.same,
                "label_only": cmp.label_only,
                "decode_only": cmp.decode_only,
                "typed_only": cmp.typed_only,
                "refused": cmp.refused,
                "folded": cmp.folded,
                "style": cmp.style,
                "display": es[0].display,
                "complete": all(e.complete for e in es),
                "symbols_differ": L.symbol_difference(fs, es),
            }
        )
    # A page the fetched sections cover (at least `COVERED` of its prose 3-grams occur in them, the
    # coverage `build_openstax.py` asks of a kept page) has a web formula for every outlined
    # element. A neighbour page that holds the end of an earlier section does not; its elements are
    # listed, not counted against the bar.
    covered = {e.id for e in inside if spans[e.page][0].coverage >= COVERED}
    unaligned = [inside[j].id for j in alignment.unaligned_elements]
    return {
        "document": name,
        "elements": len(elements),
        "elements_on_pages_outside_the_sections": len(elements) - len(inside),
        "elements_on_pages_not_covered": len(inside) - len(covered),
        "elements_on_covered_pages": len(covered),
        "aligned_on_covered_pages": len(covered & {e.id for p in pairs_raw for e in p[1]}),
        "sections": order,
        "formulas": len(flat),
        "pairs": pairs,
        "unaligned_elements": [i for i in unaligned if i in covered],
        "unaligned_elements_on_pages_not_covered": [i for i in unaligned if i not in covered],
        "unaligned_formulas_in_pages": [
            list(home[i])
            for i in alignment.unaligned_formulas
            if any(lo - L.WINDOW_SLACK <= i <= hi + L.WINDOW_SLACK for lo, hi in windows)
        ],
    }


def cmd_probe(args: argparse.Namespace) -> int:
    documents = L.load_elements(args.elements)
    reports = []
    total = Counter()
    for name, elements in sorted(documents.items()):
        slug = name.removeprefix("os_").replace("_", "-")
        report = run_document(
            name, elements, args.pdfs / f"{name}.pdf", args.sections / slug / "sections.json"
        )
        reports.append(report)
        pairs = report["pairs"]
        aligned = report["aligned_on_covered_pages"]
        unaligned = len(report["unaligned_elements"])
        in_sections = report["elements_on_covered_pages"]
        differ = sum(1 for p in pairs if not p["same"])
        print(
            f"{name}: elements {report['elements']}, on covered pages {in_sections}, "
            f"aligned {aligned}, unaligned {unaligned} "
            f"({100 * unaligned / max(in_sections, 1):.1f}%), "
            f"pairs {len(pairs)}, pairs whose characters differ {differ}"
        )
        total.update(
            elements=report["elements"],
            in_sections=in_sections,
            aligned=aligned,
            unaligned=unaligned,
            pairs=len(pairs),
            differ=differ,
        )
    print("all:", dict(total))
    dump(args.out, reports)
    return 0


# ============================================================================== label set


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--elements", type=Path, required=True)
    p.add_argument("--pdfs", type=Path, required=True)
    p.add_argument("--sections", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(func=cmd_probe)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

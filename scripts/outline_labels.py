"""Labels for outlined maths (wave 14, step 2): the label procedure, run on a set, and the private
label set.

    uv run python scripts/outline_labels.py probe --elements ELEMENTS.json --pdfs DIR \
        --sections DIR --out OUT.json
    uv run python scripts/outline_labels.py select [--root DIR]
    uv run python scripts/outline_labels.py fetch  [--root DIR]
    uv run python scripts/outline_labels.py label  [--root DIR]

`probe` runs the three parts of the label procedure (`eval/outline_labels.py`: extraction,
alignment, comparison) on a development set: documents (PDF excerpts of OpenStax books), the web
sections they were cut from (`sections.json`: `sections[].content` is the XHTML with MathML) and
the elements' characters in the format of `load_elements`. It prints counts. The report it writes
holds characters of the books and stays out of the repository.

`select`, `fetch` and `label` make the label set, in this order: OpenStax chapters that no
development set has, CC BY-NC-SA 4.0, so a private measurement. The PDFs, web pages and labels stay
under ROOT (default ~/.cache/readablestem/wave14-labels; `refuse_repo` stops a root inside the
repository); the repository gets `data/outline-labels/registry.json` (book and chapter ids, the
pinned archive version, the PDF's edition and SHA-256, the label file's SHA-256 and counts) and the
code. `select` skips with fresh5's used-section scan (`fresh5_select.used_openstax`: the sections
that registrations, manifests and hash lists under proof/ and data/ name) and prints how many
chapters it skipped, never which. This script opens no file of a held-out or sealed set itself.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
import time
import urllib.request
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

import pymupdf

from readablestem.eval import outline_labels as L
from readablestem.gold import openstax as ox

REPO = Path(__file__).resolve().parent.parent
ROOT = Path.home() / ".cache" / "readablestem" / "wave14-labels"
REGISTRY = REPO / "data" / "outline-labels" / "registry.json"
SEED = "wave14-labels|1404"
_WORD = re.compile(r"[a-z0-9]+")


def pdf_page_words(path: Path) -> list[list[str]]:
    """The text-layer words of every page of a PDF, lower-case `[a-z0-9]+`."""
    with pymupdf.open(path) as doc:
        return [_WORD.findall(page.get_text().lower()) for page in doc]


def refuse_repo(root: Path) -> None:
    """The label set is CC BY-NC-SA material: it is never written inside the repository (as
    `fresh5_select.write_private_gold` refuses for its private gold)."""
    if root.resolve().is_relative_to(REPO):
        raise SystemExit(f"{root} is inside the repository; the private set stays outside it")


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
    page_words = pdf_page_words(pdf)
    spans = L.locate_pages(page_words, stream)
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
    # A page the fetched sections cover (`L.COVERED_SHARE` of its prose 3-grams occur in them) has
    # a web formula for every outlined element. A neighbour page that holds the end of an earlier
    # section does not; its elements are listed, not counted against the bar.
    covered = {e.id for e in inside if spans[e.page][0].coverage >= L.COVERED_SHARE}
    unaligned = [inside[j].id for j in alignment.unaligned_elements]
    # The pre-decode test of "drawn as outlines" against the alignment: a formula paired with an
    # outlined element is outlined.
    paired = {tuple(h) for p in pairs for h in p["formulas"]}
    judged = L.drawn_as_outlines(page_words, spans, stream, positions, formulas)
    test = Counter(
        ("paired" if key in paired else "unpaired", "typed" if typed else "outlined")
        for key, (_page, typed) in judged.items()
    )
    return {
        "outlined_test": {f"{a}_{b}": n for (a, b), n in sorted(test.items())},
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
    test = Counter()
    for report in reports:
        test.update(report["outlined_test"])
    print("test of 'drawn as outlines' (formulas paired with an element are outlined):", dict(test))
    dump(args.out, reports)
    return 0


# ============================================================================== label set

# The books, and how many chapters of each (the brief's rule, written before anything was fetched).
BOOKS = {
    "introductory-statistics-2e": 2,
    "university-physics-volume-2": 2,
    "principles-data-science": 2,
    "calculus-volume-2": 1,
    "college-physics-2e": 1,
}
# The chapters layout-dev-1's excerpts of these books come from (calculus-volume-2 and
# college-physics-2e have none); a development set's chapter is never in the label set.
DEV1_CHAPTERS = {
    "introductory-statistics-2e": {5, 9},
    "university-physics-volume-2": {6, 11},
    "principles-data-science": {4, 7},
}
NC_SA_URL = re.compile(r"^https?://creativecommons\.org/licenses/by-nc-sa/\d+(\.\d+)?/?$")
MAX_OVERLAP = 0.20  # fresh5's stratum D: the share of a chapter's word 8-grams a used section has
CMS_PDF_URL = (
    f"{ox.OPENSTAX}/apps/cms/api/v2/pages/?type=books.Book"
    "&fields=title,high_resolution_pdf_url&limit=250"
)
_CHAPTER = re.compile(r"^(\d+)-")


def load_script(name: str):
    """A sibling script as a module (they are not a package)."""
    path = Path(__file__).resolve().parent / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def chapter_number(slug: str) -> int | None:
    match = _CHAPTER.match(slug)
    return int(match.group(1)) if match else None


def chapter_rank(book: str, chapter: int) -> str:
    """SHA-256 of `wave14-labels|1404|<book>|<chapter>`: a chapter's place in the walk."""
    return hashlib.sha256(f"{SEED}|{book}|{chapter}".encode()).hexdigest()


def chapter_pages(book: ox.Book) -> dict[int, list[ox.PageRef]]:
    """The pages of each numbered chapter: its sections and its end-of-chapter pages."""
    chapters: dict[int, list[ox.PageRef]] = {}
    for page in ox.iter_pages(book.tree):
        number = chapter_number(page.slug)
        if number is not None:
            chapters.setdefault(number, []).append(page)
    return {n: pages for n, pages in chapters.items() if any(p.section for p in pages)}


def walk_order(book: str, chapters: Iterable[int]) -> list[int]:
    return sorted(chapters, key=lambda n: chapter_rank(book, n))


def cmd_select(args: argparse.Namespace) -> int:
    """Walk each book's chapters in rank order; skip one that is a development set's, used, sealed
    or that overlaps a used section; take the first `BOOKS[book]` that pass. Prints counts only."""
    from readablestem.gold import devset

    f5 = load_script("fresh5_select")
    fetcher = ox.HttpFetcher(cache_dir=args.root / "archive", delay_seconds=1.0)
    books: dict[str, ox.Book] = {}
    for slug in BOOKS:
        book = ox.resolve_book(slug, fetcher)  # the live licence, archive and CMS
        if not all(
            u and NC_SA_URL.match(u.strip()) for u in (book.license_url, book.cms_license_url)
        ):
            raise SystemExit(f"{slug}: not CC BY-NC-SA 4.0 in both archive and CMS; stopping")
        if book.state != "live":
            raise SystemExit(f"{slug}: state {book.state!r}, not live; stopping")
        books[slug] = book
    pages_by_book = {slug: chapter_pages(book) for slug, book in books.items()}

    used, _families = f5.used_openstax(REPO)
    config = json.loads((REPO / "data" / "dev-v2" / "selection.json").read_text(encoding="utf-8"))
    config = config["config"]
    sealed = f5.sealed_check_sections(
        {b: bk for b, bk in books.items() if b in config["books"]}, config["salt"]
    )
    # The text of used and possibly sealed sections of these books and of their other editions
    # (a used section of an older edition has most of its text in the new one). An edition the
    # archive no longer serves cannot be read; its used sections are counted, not read.
    families = {f5.family(b) for b in books}
    siblings = sorted({b for b, _ in used | sealed if f5.family(b) in families and b not in books})
    readable: dict[str, ox.Book] = dict(books)
    unreadable = 0
    for sibling in siblings:
        try:
            readable[sibling] = ox.resolve_book(sibling, fetcher)
        except ox.GoldError:
            unreadable += sum(1 for b, _ in used | sealed if b == sibling)
    index = {(slug, p.slug): p for slug, book in readable.items() for p in ox.iter_pages(book.tree)}
    reference: set[tuple[str, ...]] = set()
    n_reference = 0
    for book_slug, page_slug in sorted(used | sealed):
        page = index.get((book_slug, page_slug))
        if page is not None:
            payload = fetcher.get_json(readable[book_slug].content_url(page.uuid))
            reference |= devset.ngrams(devset.words_outside_math(payload["content"]))
            n_reference += 1

    def words_of(book_slug: str, page: ox.PageRef) -> list[str]:
        payload = fetcher.get_json(books[book_slug].content_url(page.uuid))
        return devset.words_outside_math(payload["content"])

    chosen: dict[str, dict] = {}
    for slug, quota in BOOKS.items():
        book = books[slug]
        skipped: Counter[str] = Counter()
        taken: list[int] = []
        candidates = walk_order(slug, pages_by_book[slug])
        for number in candidates:
            if len(taken) >= quota:
                break
            pages = pages_by_book[slug][number]
            sections = [p for p in pages if p.section is not None]
            if number in DEV1_CHAPTERS.get(slug, set()):
                skipped["development_set"] += 1
            elif any(f5.blocked(slug, p.slug, used, set(), set()) for p in sections):
                skipped["used"] += 1
            elif any((slug, p.slug) in sealed for p in sections):
                skipped["sealed_check"] += 1
            elif (
                devset.containment([w for p in sections for w in words_of(slug, p)], reference)
                > MAX_OVERLAP
            ):
                skipped["overlap"] += 1
            else:
                taken.append(number)
        if len(taken) < quota:  # the rule is not bent: the book gives what passes
            print(f"{slug}: only {len(taken)} of {quota} chapters pass the rule")
        chosen[slug] = {
            "title": book.title,
            "archive_version": book.archive_version,
            "book_version": book.version,
            "state": book.state,
            "licence": book.license_name,
            "licence_url": book.license_url,
            "cms_licence_url": book.cms_license_url,
            "chapters": taken,
            "chapters_wanted": quota,
            "pages": {str(n): [p.slug for p in pages_by_book[slug][n]] for n in taken},
            "chapters_in_book": len(pages_by_book[slug]),
            "skipped": dict(skipped),
        }
        print(
            f"{slug}: chapters {taken} of {len(pages_by_book[slug])}; skipped before them "
            f"{dict(skipped)}"
        )
    print(
        f"used-section scan: {len(used)} used, {len(sealed)} possibly sealed, "
        f"{n_reference} of them read as overlap reference (these books and their other "
        f"editions), {unreadable} in editions the archive does not serve; "
        f"requests {fetcher.requests_made}"
    )
    dump(
        args.root / "selection.json",
        {
            "seed": SEED,
            "rule": "chapters ranked by SHA-256 of 'wave14-labels|1404|<book>|<chapter>'",
            "max_overlap_8gram": MAX_OVERLAP,
            "books": chosen,
        },
    )
    return 0


def pdf_edition(book_slug: str, fetcher: ox.HttpFetcher) -> dict:
    """The CMS's high-resolution PDF address of a book, read live."""
    items = fetcher.get_json(CMS_PDF_URL).get("items", [])
    item = next((i for i in items if (i.get("meta") or {}).get("slug") == book_slug), None)
    url = (item or {}).get("high_resolution_pdf_url")
    if not url:
        raise SystemExit(f"{book_slug}: the CMS has no high-resolution PDF address")
    return {"url": url}


def download(url: str, target: Path, delay: float = 1.0) -> dict:
    """Fetch a file once (kept if present), politely. Returns its size, SHA-256 and the headers
    that say which edition it is."""
    headers: dict[str, str] = {}
    if not target.exists():
        time.sleep(delay)
        request = urllib.request.Request(url, headers={"User-Agent": ox.USER_AGENT})
        part = target.with_suffix(".part")
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(request, timeout=600) as response, part.open("wb") as out:
            headers = {
                k: response.headers[k]
                for k in ("Last-Modified", "ETag", "Content-Length")
                if response.headers.get(k)
            }
            while chunk := response.read(1 << 20):
                out.write(chunk)
        part.rename(target)
    return {
        "bytes": target.stat().st_size,
        "sha256": file_sha256(target),
        "headers": headers,
    }


def cmd_fetch(args: argparse.Namespace) -> int:
    """The chosen chapters' web sections and each book's PDF, into ROOT; then the chapters' pages
    cut from the PDF (the pages `L.locate_pages` gives the sections)."""
    selection = json.loads((args.root / "selection.json").read_text(encoding="utf-8"))
    fetcher = ox.HttpFetcher(cache_dir=args.root / "archive", delay_seconds=1.0)
    record: dict[str, dict] = {}
    for slug, info in selection["books"].items():
        book = ox.resolve_book(
            slug, fetcher, pin=ox.BookPin(info["archive_version"], info["book_version"])
        )
        wanted = {s for slugs in info["pages"].values() for s in slugs}
        sections = []
        for page in ox.iter_pages(book.tree):
            if page.slug in wanted:
                content = fetcher.get_json(book.content_url(page.uuid)).get("content", "")
                sections.append({"slug": page.slug, "title": page.title, "content": content})
        web = args.root / "web" / slug / "sections.json"
        dump(web, {"slug": slug, "archive": book.archive_path, "sections": sections})
        edition = pdf_edition(slug, fetcher)
        pdf = args.root / "pdf" / f"{slug}.pdf"
        edition.update(download(edition["url"], pdf))
        stream = {s["slug"]: L.prose_stream(s["content"])[0] for s in sections}
        spans = L.locate_pages(pdf_page_words(pdf), stream)
        covered = sorted(p for p, found in spans.items() if found[0].coverage >= L.COVERED_SHARE)
        cut = args.root / "cut" / f"{slug}.pdf"
        cut.parent.mkdir(parents=True, exist_ok=True)
        with pymupdf.open(pdf) as src, pymupdf.open() as out:
            for page in covered:
                out.insert_pdf(src, from_page=page, to_page=page)
            out.save(cut)
        dump(
            args.root / "cut" / f"{slug}.json",
            {"pages": covered, "spans": {str(p): [vars(s) for s in spans[p]] for p in covered}},
        )
        record[slug] = {"pdf": edition, "sections": len(sections), "cut_pages": len(covered)}
        print(
            f"{slug}: {len(sections)} web pages, PDF {edition['bytes'] >> 20} MB, "
            f"{len(covered)} PDF pages cut"
        )
    dump(args.root / "fetch.json", record)
    return 0


LABELS_PER_BOOK = 40
MIN_DRAWN = 2  # a label of one drawn character says little: the formula needs at least two


def label_rank(book: str, section: str, index: int) -> str:
    """SHA-256 of `wave14-labels|1404|<book>|<section>|<formula index>`: a formula's place in
    the draw."""
    return hashlib.sha256(f"{SEED}|{book}|{section}|{index}".encode()).hexdigest()


def book_candidates(slug: str, root: Path) -> tuple[list[dict], dict]:
    """The formulas of a book's chosen chapters that the PDF draws as outlines (by the test that
    needs no decode), each with the page it is on (0-based, in the whole book's PDF)."""
    meta = json.loads((root / "web" / slug / "sections.json").read_text(encoding="utf-8"))
    cut = json.loads((root / "cut" / f"{slug}.json").read_text(encoding="utf-8"))
    formulas: dict[str, list[L.Formula]] = {}
    positions: dict[str, list[int]] = {}
    stream: dict[str, list[str]] = {}
    for sec in meta["sections"]:
        formulas[sec["slug"]] = L.extract_formulas(sec["content"])
        stream[sec["slug"]], positions[sec["slug"]] = L.prose_stream(sec["content"])
    words = pdf_page_words(root / "cut" / f"{slug}.pdf")
    spans = L.locate_pages(words, stream)
    judged = L.drawn_as_outlines(words, spans, stream, positions, formulas)
    rows = []
    counts: Counter[str] = Counter()
    for (section, index), (page, typed) in sorted(judged.items()):
        formula = formulas[section][index]
        counts["judged"] += 1
        if typed:
            counts["typed"] += 1
            continue
        if len(formula.chars()) < MIN_DRAWN:
            counts["too_short"] += 1
            continue
        counts["candidates"] += 1
        rows.append(
            {
                "book": slug,
                "section": section,
                "index": index,
                "display": formula.display,
                "page": cut["pages"][page],
                "rank": label_rank(slug, section, index),
                "chars": [list(c) for c in formula.chars()],
                "tags": [list(t) for t in formula.tags],
            }
        )
    counts["formulas_in_sections"] = sum(len(v) for v in formulas.values())
    return rows, dict(counts)


def cmd_label(args: argparse.Namespace) -> int:
    """Draw `LABELS_PER_BOOK` formulas per book by rank from those the PDF draws as outlines.
    The label file goes under ROOT, the registry (counts and hashes only) into the repository."""
    selection = json.loads((args.root / "selection.json").read_text(encoding="utf-8"))
    fetched = json.loads((args.root / "fetch.json").read_text(encoding="utf-8"))
    labels: list[dict] = []
    books: dict[str, dict] = {}
    for slug, info in selection["books"].items():
        rows, counts = book_candidates(slug, args.root)
        chosen = sorted(rows, key=lambda r: r["rank"])[:LABELS_PER_BOOK]
        labels += chosen
        pdf = fetched[slug]["pdf"]
        books[slug] = {
            "title": info["title"],
            "licence": info["licence"],
            "licence_url": info["licence_url"],
            "archive_version": info["archive_version"],
            "book_version": info["book_version"],
            "chapters": info["chapters"],
            "chapters_wanted": info["chapters_wanted"],
            "chapters_in_book": info["chapters_in_book"],
            "chapters_skipped_before": info["skipped"],
            "web_pages": fetched[slug]["sections"],
            "pdf": {
                "url": pdf["url"],
                "last_modified": pdf["headers"].get("Last-Modified"),
                "etag": pdf["headers"].get("ETag"),
                "bytes": pdf["bytes"],
                "sha256": pdf["sha256"],
            },
            "pdf_pages_cut": fetched[slug]["cut_pages"],
            "formulas": counts,
            "labels": {
                "total": len(chosen),
                "inline": sum(1 for r in chosen if r["display"] == "inline"),
                "display": sum(1 for r in chosen if r["display"] == "display"),
            },
        }
        print(f"{slug}: {books[slug]['labels']} of {counts['candidates']} candidates; {counts}")
    labels_path = args.root / "labels.json"
    dump(labels_path, {"format": "outline-labels-1", "seed": SEED, "labels": labels})
    registry = {
        "format": "outline-label-registry-1",
        "purpose": "private label set for the outline decode (wave 14); only this file is in git",
        "seed": SEED,
        "rule": {
            "chapters": "ranked by SHA-256 of 'wave14-labels|1404|<book>|<chapter>'; one that is a "
            "development set's, used by an earlier set, possibly sealed, or whose word 8-grams "
            f"overlap used sections by more than {MAX_OVERLAP:.0%} is skipped",
            "labels": f"{LABELS_PER_BOOK} per book, by SHA-256 of "
            "'wave14-labels|1404|<book>|<section>|<formula index>', among formulas with at least "
            f"{MIN_DRAWN} drawn characters that the PDF's text layer does not hold at their place",
        },
        "licence_note": "OpenStax books, CC BY-NC-SA 4.0 (the live licence read in the archive and "
        "the CMS). The set is private: a measurement, never published or committed.",
        "books": books,
        "labels_sha256": file_sha256(labels_path),
        "labels_total": len(labels),
    }
    dump(REGISTRY, registry)
    print(f"{len(labels)} labels; registry {REGISTRY}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--elements", type=Path, required=True)
    p.add_argument("--pdfs", type=Path, required=True)
    p.add_argument("--sections", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(func=cmd_probe)
    for name, func in (("select", cmd_select), ("fetch", cmd_fetch), ("label", cmd_label)):
        p = sub.add_parser(name)
        p.add_argument("--root", type=Path, default=ROOT)
        p.set_defaults(func=func)
    args = parser.parse_args()
    if getattr(args, "root", None) is not None:
        refuse_repo(args.root)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

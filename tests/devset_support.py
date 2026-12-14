"""Tiny extended development sets for the tests: one synthetic OpenStax page and two
authored documents, written the way the removed `gold devset build` wrote a real set (its
writers are below; the command is in git at 079619a8)."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from readablestem.gold import devset as ds
from readablestem.gold import devset_classify as dc
from readablestem.gold import openstax as ox

NS = "http://www.w3.org/1998/Math/MathML"

PAGE = f"""<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head><body>
<h2>Systems of equations</h2><h3>Key Takeaways</h3>
<p id="p1">A sample of H<sub>2</sub>O at 1.0 g/cm<sup>3</sup> and <sup>14</sup>C.</p>
<ol start="3"><li><math xmlns="{NS}" display="inline"><mfrac><mn>1</mn><mn>2</mn></mfrac>
</math> of it</li></ol>
<div data-type="equation" id="e1"><math xmlns="{NS}" display="block"><mrow><mo>{{</mo><mtable>
<mtr><mtd><mi>x</mi><mo>=</mo><mn>1</mn></mtd></mtr><mtr><mtd><mi>y</mi><mo>=</mo><mn>2</mn></mtd>
</mtr></mtable></mrow></math></div>
<h3>Key Takeaways</h3>
<pre>print(1)</pre>
<dl><dt>term</dt><dd>meaning</dd></dl>
<table><tr><th>a</th></tr><tr><td>1</td></tr></table>
</body></html>"""


def book() -> ox.Book:
    return ox.Book(
        slug="demo",
        title="Demo",
        uuid="u",
        version="v1",
        archive_path="/apps/archive/20990101.000000",
        state="live",
        license_name="Creative Commons Attribution License",
        license_url="http://creativecommons.org/licenses/by/4.0/",
        cms_license_name=None,
        cms_license_url=None,
        authors=["A. Author"],
    )


def page(slug: str = "1-1-demo") -> ox.PageRef:
    return ox.PageRef("p-uuid", slug, "1.1 Demo", 1, 1)


def write_authored(pool: Path, doc: str, variant: str) -> None:
    folder = pool / doc
    folder.mkdir(parents=True)
    record = {
        "id": f"authored/{doc}/hd-000",
        "source": "authored",
        "kind": "heading",
        "book_slug": "authored-latex",
        "page_slug": doc,
        "page_title": doc,
        "toolchain": "tectonic",
        "variant": variant,
        "pdf": f"authored/{doc}/{doc}.pdf",
        "classes": ["heading_sentence"],
        "text": "A sentence.",
        "level": 1,
    }
    (folder / "gold.jsonl").write_bytes(jsonl_bytes([record]))
    (folder / f"{doc}.pdf").write_bytes(b"%PDF-1.4 fake")


def tiny_set(tmp_path: Path) -> Path:
    """A dev part and a sealed check part."""
    pool = tmp_path / "pool"
    write_authored(pool, "doc-a", "dev")
    write_authored(pool, "doc-a-chk", "check")
    records = [{**r, "classes": []} for r in ox.build_page_records(book(), page(), PAGE, "d")]
    dev_files = {
        **openstax_files({("demo", "1-1-demo"): records}, {"demo": book()}, "2026-10-14"),
        **authored_files(pool, "dev"),
    }
    check_files = authored_files(pool, "check")
    root = tmp_path / "set"
    for path, data in dev_files.items():
        (root / "dev" / path).parent.mkdir(parents=True, exist_ok=True)
        (root / "dev" / path).write_bytes(data)
    dev_manifest = part_manifest(dev_files, part="dev", date="2026-10-14")
    (root / "dev" / "manifest.json").write_bytes(manifest_json(dev_manifest))
    check_manifest = part_manifest(check_files, part="check", date="2026-10-14")
    archive = make_tar_gz({**check_files, "manifest.json": manifest_json(check_manifest)})
    (root / ds.CHECK_ARCHIVE).write_bytes(archive)
    seal = seal_record(archive, check_files, check_manifest, "2026-10-14")
    (root / ds.SEAL_FILE).write_text(json.dumps(seal), encoding="utf-8")
    return root


# ---------------------------------------------- the writers of the removed builder


def count_items(records: Iterable[Mapping]) -> Counter[str]:
    """Items per class. A script record counts each of its runs; every other record counts
    once per class it carries."""
    counts: Counter[str] = Counter()
    for record in records:
        if record.get("kind") == "script":
            counts.update(run["class"] for run in record.get("runs", []))
        else:
            counts.update(record.get("classes") or [])
    return counts


def jsonl_bytes(records: Iterable[Mapping]) -> bytes:
    return b"".join(
        json.dumps(r, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n" for r in records
    )


def part_records(files: Mapping[str, bytes]) -> list[dict]:
    """Every gold record of a part, in path order."""
    out: list[dict] = []
    for path in sorted(files):
        if path.endswith(".jsonl"):
            out.extend(ds.parse_jsonl(files[path]))
    return out


def manifest_json(manifest: Mapping) -> bytes:
    return (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def total_class_counts(manifest: Mapping) -> dict[str, int]:
    counts = manifest["class_counts"]
    return {c: counts["openstax"].get(c, 0) + counts["authored"].get(c, 0) for c in dc.CLASS_IDS}


def make_tar_gz(files: Mapping[str, bytes]) -> bytes:
    """A reproducible .tar.gz: sorted names, fixed owner and time, gzip header time 0."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(files):
            info = tarfile.TarInfo(name)
            info.size = len(files[name])
            info.mtime = 0
            info.mode = 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(files[name]))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0, compresslevel=9) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def openstax_files(
    pages: Mapping[tuple[str, str], list[dict]], books: Mapping[str, ox.Book], retrieved_at: str
) -> dict[str, bytes]:
    """Part files for OpenStax pages: one JSONL per page, one _book.json per book."""
    files: dict[str, bytes] = {}
    used = sorted({book for book, _ in pages})
    for (book, slug), records in sorted(pages.items()):
        files[f"openstax/{book}/{slug}.jsonl"] = jsonl_bytes(records)
    for book in used:
        meta = books[book].metadata() | {"retrieved_at": retrieved_at}
        files[f"openstax/{book}/_book.json"] = (
            json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")
    return files


def authored_files(pool_dir: Path, variant: str) -> dict[str, bytes]:
    """Part files for the authored documents of one variant ("dev" or "check") found in
    `pool_dir` (the builder's output: one folder per document with gold.jsonl), and the
    index the tables task needs for the documents that have tables."""
    files: dict[str, bytes] = {}
    with_tables: list[dict] = []
    for doc in sorted(p for p in pool_dir.iterdir() if p.is_dir()):
        gold = doc / "gold.jsonl"
        if not gold.is_file():
            continue
        records = ds.parse_jsonl(gold.read_bytes())
        if not records:
            continue
        variants = {r.get("variant") for r in records}
        if variants != {variant}:
            continue
        for path in sorted(p for p in doc.rglob("*") if p.is_file()):
            files[f"authored/{doc.name}/{path.relative_to(doc).as_posix()}"] = path.read_bytes()
        if any(r["kind"] == "table" for r in records):
            pdf = records[0]["pdf"].removeprefix("authored/")
            with_tables.append(
                {
                    "id": doc.name,
                    "pdf": pdf,
                    "gold": f"{doc.name}/gold.jsonl",
                    "toolchain": records[0]["toolchain"],
                }
            )
    if with_tables:
        # The tables task reads authored documents through an index (eval.tables).
        index = {"schema_version": 1, "documents": with_tables}
        files["authored/index.json"] = (json.dumps(index, indent=2) + "\n").encode("utf-8")
    return files


def part_manifest(files: Mapping[str, bytes], *, part: str, date: str) -> dict:
    """manifest.json of a part: every file with its hash, the records and the class counts."""
    entries = []
    totals: Counter[str] = Counter()
    by_source: dict[str, Counter[str]] = {"openstax": Counter(), "authored": Counter()}
    books: dict[str, dict] = {}
    docs: dict[str, dict] = {}
    for path in sorted(files):
        data = files[path]
        entry: dict[str, Any] = {"path": path, "sha256": ds.sha256_bytes(data), "bytes": len(data)}
        if path.endswith(".jsonl"):
            records = ds.parse_jsonl(data)
            kinds = Counter(r["kind"] for r in records)
            entry["records"] = len(records)
            entry["counts"] = dict(sorted(kinds.items()))
            totals.update(kinds)
            source = records[0]["source"] if records else "openstax"
            by_source[source].update(count_items(records))
            if source == "authored" and records:
                docs[records[0]["page_slug"]] = {
                    "id": records[0]["page_slug"],
                    "title": records[0]["page_title"],
                    "toolchain": records[0]["toolchain"],
                    "variant": records[0]["variant"],
                    "pdf": records[0]["pdf"],
                }
        if path.endswith("_book.json"):
            meta = json.loads(data)
            books[meta["slug"]] = meta
        entries.append(entry)
    return {
        "schema_version": 1,
        "set": ds.DEVSET,
        "part": part,
        "generated_by": "readablestem gold build --set dev-v2",
        "date": date,
        "files": entries,
        "books": dict(sorted(books.items())),
        "authored_documents": [docs[k] for k in sorted(docs)],
        "totals": dict(sorted(totals.items())),
        "class_counts": {
            "openstax": {c: by_source["openstax"][c] for c in dc.CLASS_IDS},
            "authored": {c: by_source["authored"][c] for c in dc.CLASS_IDS},
        },
    }


def seal_record(archive: bytes, files: Mapping[str, bytes], manifest: Mapping, date: str) -> dict:
    """SEAL.json: what is recorded about the check part, with no item names in it."""
    ids = sorted(r["id"] for r in part_records(files))
    return {
        "schema_version": 1,
        "set": ds.DEVSET,
        "part": "check",
        "sealed_on": date,
        "archive": ds.CHECK_ARCHIVE,
        "archive_sha256": ds.sha256_bytes(archive),
        "archive_bytes": len(archive),
        "manifest_sha256": ds.sha256_bytes(manifest_json(manifest)),
        "files": len(files),
        "records": len(ids),
        "record_ids_sha256": ds.sha256_bytes("\n".join(ids).encode("utf-8")),
        "class_counts": total_class_counts(manifest),
        "rule": (
            "The check part is not read while building. Its sections are the greedy choice "
            f"among the {int(ds.CHECK_SHARE * 100)}% of candidate sections whose SHA-256 of "
            "salt:book/slug falls below the share (selection.json, check_rule); its authored "
            "documents are fresh draws from the same generators (variant check). A run on it "
            "reports totals only."
        ),
    }

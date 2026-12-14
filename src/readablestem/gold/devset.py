"""The extended development set (dev-v2): classes the first development set cannot see.

Tier 2 accuracy work (backlog item T2-0) needs a development set that contains the
failures the held-out run found: inline stacked fractions, systems and determinants cut
into rows, equations pasted as pictures, chemistry and nuclide notation, flattened
sub- and superscripts, large slide formulas, repeated headings and so on. The original
development set is 30 physics equations at the scorer's ceiling and shows none of them.

The set is built from two kinds of material, both licensed for publication:

- **OpenStax sections** (CC BY 4.0, retired first editions allowed, see
  proof/DECISION-retired-editions-2026-10-13.md), with the answer key taken from the
  published MathML, headings, tables, glossaries and the page's own sub- and superscripts.
- **Authored documents** (MIT, `data/dev-v2/authored/build_authored.py`): LaTeX built by
  Tectonic, Word documents exported by LibreOffice and HTML printed by Chromium, with the
  answer key known by construction.

Two rules keep it away from the held-out set. No section of a book that has a held-out
section is used, and every chosen section is checked against the registered 15 sections:
the share of its word 8-grams (visible text, MathML removed, the same measure as
proof/selection/features.py) found in the held-out text must stay below `NEAR_DUP`.

The set has two parts. `dev` is for building. `check` is small, is stored only as a
sealed archive whose SHA-256 is recorded in `SEAL.json`, and is run only for a quick
sanity check before a merge: it is never read or printed item by item.

Nothing here calls a model or reads the clock; dates are passed in.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import re
import tarfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from readablestem.gold import devset_classify as dc
from readablestem.gold import heldout as heldout_registry
from readablestem.gold import openstax as ox

DEVSET = "dev-v2"
DATA_DIR = Path("data") / "dev-v2"
SELECTION_FILE = "selection.json"
SEAL_FILE = "SEAL.json"
CHECK_ARCHIVE = "check.sealed.tar.gz"
PARTS = ("dev", "check")
NEAR_DUP = 0.05  # same threshold as proof/selection/features.py
MIN_WORDS = 300
# A section printing to more pages than this is not used. It was the pipeline's page limit
# (config.Settings.max_pages_per_job) when the set was chosen; the limit is 100 now, and the
# number stays so that the committed set and its manifests are the same set.
MAX_SECTION_PAGES = 30
CHECK_SHARE = 0.15  # share of the candidate pool whose hash puts it in the check part
LICENSE_AUTHORED = {
    "license_name": "MIT License",
    "license_url": "https://opensource.org/licenses/MIT",
}


class DevsetError(RuntimeError):
    """The extended development set on disk is not what its manifest says."""


# ----------------------------------------------------------------------- hashing


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def hash_fraction(salt: str, key: str) -> float:
    """A number in [0, 1) from the SHA-256 of "salt:key": the same everywhere, no RNG."""
    digest = hashlib.sha256(f"{salt}:{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def part_of(salt: str, book: str, slug: str) -> str:
    """Which part of the set an OpenStax section belongs to, by hash alone."""
    return "check" if hash_fraction(salt, f"{book}/{slug}") < CHECK_SHARE else "dev"


# ------------------------------------------------------------------ text overlap


def words_outside_math(xhtml: str) -> list[str]:
    """Visible words of the page body: head, style, script and MathML removed (the measure
    of proof/selection/features.py)."""
    body = re.sub(r"<head\b.*?</head>", " ", xhtml, flags=re.S | re.I)
    body = re.sub(r"<(style|script)\b.*?</\1>", " ", body, flags=re.S | re.I)
    body = re.sub(r"<math\b.*?</math>", " ", body, flags=re.S | re.I)
    body = re.sub(r"<[^>]+>", " ", body)
    return re.findall(r"[a-z0-9]+", html.unescape(body).lower())


def ngrams(words: Sequence[str], n: int = 8) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def containment(words: Sequence[str], reference: set[tuple[str, ...]]) -> float:
    """Share of the page's word 8-grams that occur in `reference`."""
    grams = ngrams(words)
    return len(grams & reference) / len(grams) if grams else 0.0


def heldout_grams(fetcher: ox.Fetcher) -> set[tuple[str, ...]]:
    """Word 8-grams of the 15 registered held-out sections. `fetcher` must cache outside
    the repository (the held-out folder, `cli.heldout`); it reads, hashes and discards."""
    reg = heldout_registry.REGISTERED
    grams: set[tuple[str, ...]] = set()
    for book_slug, slugs in reg.pages.items():
        book = ox.resolve_book(book_slug, fetcher, pin=reg.pins[book_slug])
        pages = {p.slug: p for p in ox.iter_pages(book.tree)}
        for slug in slugs:
            xhtml = fetcher.get_json(book.content_url(pages[slug].uuid))["content"]
            grams |= ngrams(words_outside_math(xhtml))
    return grams


def heldout_books() -> frozenset[str]:
    return frozenset(s.book for s in heldout_registry.REGISTERED.sections)


def is_heldout(book: str, slug: str) -> bool:
    return heldout_registry.REGISTERED.section(slug, book) is not None


# ----------------------------------------------------------------------- archives


def read_tar_gz(data: bytes) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            name = member.name
            if name.startswith(("/", "..")) or ".." in Path(name).parts:
                raise DevsetError(f"unsafe path in archive: {name}")
            handle = tar.extractfile(member)
            if handle is not None:
                files[name] = handle.read()
    return files


# --------------------------------------------------------------------- part files


def parse_jsonl(data: bytes) -> list[dict]:
    return [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]


# ------------------------------------------------------------------------- summary

_GROUP_ORDER = {"maths": 0, "image": 1, "notation": 2, "prose": 3, "structure": 4}


def summary_rows(
    dev: Mapping, check_counts: Mapping[str, int] | None = None
) -> list[dict[str, Any]]:
    """One row per class: target, OpenStax and authored items in dev, dev total, check."""
    rows = []
    for cls in sorted(dc.CLASSES, key=lambda c: (_GROUP_ORDER[c.group], c.id)):
        openstax = dev["class_counts"]["openstax"].get(cls.id, 0)
        authored = dev["class_counts"]["authored"].get(cls.id, 0)
        rows.append(
            {
                "id": cls.id,
                "label": cls.label,
                "unit": cls.unit,
                "backlog": cls.backlog,
                "target": cls.target,
                "openstax": openstax,
                "authored": authored,
                "dev": openstax + authored,
                "check": None if check_counts is None else check_counts.get(cls.id, 0),
            }
        )
    return rows


def summary_markdown(rows: Sequence[Mapping[str, Any]]) -> str:
    lines = [
        "| Class | Item | Backlog | Target | OpenStax | Authored | Dev | Check |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        check = "" if r["check"] is None else str(r["check"])
        lines.append(
            f"| {r['label']} (`{r['id']}`) | {r['unit']} | {r['backlog']} | {r['target']} "
            f"| {r['openstax']} | {r['authored']} | {r['dev']} | {check} |"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------- seal/verify


def seal_problems(root: Path) -> list[str]:
    """Why the sealed archive is not the recorded one; an empty list when it is."""
    seal_path = root / SEAL_FILE
    archive_path = root / CHECK_ARCHIVE
    if not seal_path.is_file():
        return [f"{SEAL_FILE} is missing"]
    if not archive_path.is_file():
        return [f"{CHECK_ARCHIVE} is missing"]
    seal = json.loads(seal_path.read_text(encoding="utf-8"))
    data = archive_path.read_bytes()
    problems = []
    if sha256_bytes(data) != seal["archive_sha256"]:
        problems.append(
            f"{CHECK_ARCHIVE} has SHA-256 {sha256_bytes(data)}, the seal records "
            f"{seal['archive_sha256']}"
        )
    elif len(data) != seal["archive_bytes"]:
        problems.append(
            f"{CHECK_ARCHIVE} has {len(data)} bytes, the seal records {seal['archive_bytes']}"
        )
    return problems


def dev_problems(root: Path) -> list[str]:
    """Checks of the dev part against its manifest and the held-out rules."""
    dev = root / "dev"
    manifest_path = dev / "manifest.json"
    if not manifest_path.is_file():
        return [f"{manifest_path} is missing"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    problems: list[str] = []
    listed = {e["path"]: e for e in manifest["files"]}
    on_disk = {
        p.relative_to(dev).as_posix()
        for p in dev.rglob("*")
        if p.is_file() and p.name != "manifest.json"
    }
    for path in sorted(on_disk - listed.keys()):
        problems.append(f"{path} is not in the manifest")
    for path, entry in sorted(listed.items()):
        file = dev / path
        if not file.is_file():
            problems.append(f"{path} is listed in the manifest but missing")
        elif sha256_file(file) != entry["sha256"]:
            problems.append(f"{path} does not match its manifest hash")
    held_books = heldout_books()
    for path in sorted(on_disk):
        if not path.endswith(".jsonl"):
            continue
        for record in parse_jsonl((dev / path).read_bytes()):
            if record.get("source") != "openstax":
                continue
            if record["book_slug"] in held_books or is_heldout(
                record["book_slug"], record["page_slug"]
            ):
                problems.append(f"{record['id']} comes from a held-out section or book")
                break
            unknown = [c for c in record.get("classes", []) if c not in dc.CLASS_IDS]
            if unknown:
                problems.append(f"{record['id']} has unknown classes {unknown}")
    return problems


def verify(root: Path) -> list[str]:
    return dev_problems(root) + seal_problems(root)


def check_cache_dir(cache_root: Path, seal: Mapping) -> Path:
    return cache_root / f"check-{seal['archive_sha256'][:16]}"


def load_check_part(root: Path, cache_root: Path) -> Path:
    """The sealed part as a gold folder under `cache_root` (outside the repository),
    extracted once; refuses an archive that is not the recorded one."""
    problems = seal_problems(root)
    if problems:
        raise DevsetError("; ".join(problems))
    seal = json.loads((root / SEAL_FILE).read_text(encoding="utf-8"))
    target = check_cache_dir(cache_root, seal)
    marker = target / ".sealed-ok"
    if marker.is_file() and marker.read_text(encoding="utf-8") == seal["archive_sha256"]:
        return target
    files = read_tar_gz((root / CHECK_ARCHIVE).read_bytes())
    target.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    marker.write_text(seal["archive_sha256"], encoding="utf-8")
    return target

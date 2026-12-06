"""The extended development set: selection, parts, seal and the committed files.

The first half builds tiny sets in a temporary folder with synthetic pages. The second half
checks the committed set (data/dev-v2) against its own manifest and against the rules it
was built under; it reads the sealed archive only to compare hashes and section names.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from devset_support import tiny_set
from readablestem.gold import devset as ds
from readablestem.gold import heldout as heldout_registry

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / "data" / "dev-v2"
# -------------------------------------------------------------------- the choice


def cand(key: str, pages: int, **counts: int) -> ds.Candidate:
    book_slug, slug = key.split("/")
    return ds.Candidate(
        book_slug, slug, key, words=pages * 320, equations=0, figures=0, tables=0, overlap=0.0,
        counts=counts, xhtml_grams={(key, str(i)) for i in range(20)},
    )  # fmt: skip


# --------------------------------------------------------------- archive and seal


def test_an_archive_with_a_path_that_leaves_the_folder_is_refused() -> None:
    import io
    import tarfile

    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        info = tarfile.TarInfo("../evil")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(ds.DevsetError, match="unsafe path"):
        ds.read_tar_gz(raw.getvalue())


def test_a_set_that_matches_its_manifest_and_seal_verifies(tmp_path: Path) -> None:
    assert ds.verify(tiny_set(tmp_path)) == []


def test_a_changed_dev_file_a_stray_file_and_a_missing_file_are_reported(tmp_path: Path) -> None:
    root = tiny_set(tmp_path)
    gold = root / "dev" / "authored" / "doc-a" / "gold.jsonl"
    gold.write_bytes(gold.read_bytes() + b"\n")
    (root / "dev" / "extra.txt").write_text("x", encoding="utf-8")
    (root / "dev" / "authored" / "doc-a" / "doc-a.pdf").unlink()
    problems = ds.verify(root)
    assert any("authored/doc-a/gold.jsonl does not match" in p for p in problems)
    assert any("extra.txt is not in the manifest" in p for p in problems)
    assert any("doc-a.pdf is listed in the manifest but missing" in p for p in problems)


def test_a_dev_record_from_a_held_out_section_is_reported(tmp_path: Path, monkeypatch) -> None:
    root = tiny_set(tmp_path)
    monkeypatch.setattr(ds, "is_heldout", lambda b, s: (b, s) == ("demo", "1-1-demo"))
    assert any("held-out" in p for p in ds.verify(root))


def test_a_changed_check_archive_is_reported_and_never_extracted(tmp_path: Path) -> None:
    root = tiny_set(tmp_path)
    archive = root / ds.CHECK_ARCHIVE
    archive.write_bytes(archive.read_bytes() + b"x")
    assert any("SHA-256" in p for p in ds.verify(root))
    with pytest.raises(ds.DevsetError, match="SHA-256"):
        ds.load_check_part(root, tmp_path / "cache")
    assert not (tmp_path / "cache").exists()


# ------------------------------------------------------------- the committed set

committed = pytest.mark.skipif(
    not (ROOT / "dev" / "manifest.json").is_file(), reason="data/dev-v2 is not built"
)


@committed
def test_the_committed_dev_part_matches_its_manifest_and_the_seal_matches_the_archive() -> None:
    assert ds.verify(ROOT) == []


@committed
def test_no_dev_section_is_a_held_out_section_or_from_a_held_out_book() -> None:
    held = {(s.book, s.slug) for s in heldout_registry.REGISTERED.sections}
    books = {b for b, _ in held}
    for path in (ROOT / "dev" / "openstax").glob("*/*.jsonl"):
        book = path.parent.name
        assert book not in books and (book, path.stem) not in held

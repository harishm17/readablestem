"""`gold devset ...` and `eval ... --set dev-v2` (offline; Chromium and the model are replaced)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from devset_support import tiny_set
from readablestem.cli import eval_cli
from readablestem.cli.main import main
from readablestem.eval import devset_media
from readablestem.gold import devset as ds
from readablestem.pipeline import equation_step
from test_eval_support import FakeMedia, fake_transcribe, settings

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(eval_cli, "_settings", lambda: settings())
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))  # where the check part goes


class Media:
    """Stands in for DevSetMedia (same constructor), handing out FakeMedia."""

    built: list[tuple] = []  # noqa: RUF012 - reset by the fixture

    def __init__(self, gold_dir, cache_dir, fetcher, *, paper="Letter") -> None:
        Media.built.append((gold_dir, cache_dir, fetcher.cache_dir))
        self.media = FakeMedia()

    def __enter__(self):
        return self.media

    def __exit__(self, *exc):
        return None


@pytest.fixture
def media(monkeypatch):
    Media.built = []
    monkeypatch.setattr(devset_media, "DevSetMedia", Media)
    monkeypatch.setattr(equation_step, "transcribe", fake_transcribe)


def run(root: Path, *extra: str, part: str = "dev") -> int:
    argv = ["eval", "pipeline", "--task", "equations", "--set", "dev-v2", "--part", part]
    return main([*argv, "--devset-dir", str(root), "--fake", "--date", "2026-10-14", *extra])


def test_verify_summary_and_a_damaged_set(tmp_path, capsys) -> None:
    root = tiny_set(tmp_path)
    assert main(["gold", "devset", "verify", "--root", str(root)]) == 0
    assert "check part is the sealed archive" in capsys.readouterr().out
    assert main(["gold", "devset", "summary", "--root", str(root), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {r["id"] for r in rows} >= {"inline_fraction", "hyphen_break"}
    assert next(r for r in rows if r["id"] == "heading_sentence")["dev"] == 1
    (root / "dev" / "manifest.json").unlink()
    assert main(["gold", "devset", "verify", "--root", str(root)]) == 1
    assert "manifest.json is missing" in capsys.readouterr().err


def test_the_check_part_runs_from_the_sealed_archive_and_stays_outside_the_repository(
    tmp_path, media
) -> None:
    root = tiny_set(tmp_path)
    assert run(root, part="check") == 0
    ((gold_dir, cache_dir, archive_cache),) = Media.built
    xdg = tmp_path / "xdg" / "readablestem" / "dev-v2"
    assert xdg in gold_dir.parents
    assert cache_dir == xdg / "eval-cache" and archive_cache == xdg / "openstax"
    report = json.loads((xdg / "reports" / "check-equations.json").read_text(encoding="utf-8"))
    seal = json.loads((root / ds.SEAL_FILE).read_text(encoding="utf-8"))
    assert report["part"] == "check" and report["seal_archive_sha256"] == seal["archive_sha256"]
    assert "authored/" not in json.dumps(report)


def test_the_check_part_refuses_item_rows_and_places_inside_the_repository(
    tmp_path, media, capsys
) -> None:
    root = tiny_set(tmp_path)
    assert run(root, "--items", str(tmp_path / "i.jsonl"), part="check") == 2
    assert "item by item" in capsys.readouterr().err
    assert run(root, "--out", str(REPO / "data" / "eval" / "x.json"), part="check") == 2
    assert "is inside the repository" in capsys.readouterr().err
    assert run(root, "--cache", str(REPO / ".cache" / "x"), part="check") == 2
    assert Media.built == []


def test_a_set_that_is_not_intact_is_not_run(tmp_path, media, capsys) -> None:
    root = tiny_set(tmp_path)
    archive = root / ds.CHECK_ARCHIVE
    archive.write_bytes(archive.read_bytes() + b"x")
    assert run(root, part="check") == 2
    assert "not intact" in capsys.readouterr().err
    gold = root / "dev" / "authored" / "doc-a" / "gold.jsonl"
    gold.write_bytes(gold.read_bytes() + b"\n")
    assert run(root) == 2
    assert "does not match its manifest hash" in capsys.readouterr().err
    assert Media.built == []


def test_a_dev_part_report_names_the_repository_folder_reproduce_hashes(
    tmp_path, media, monkeypatch
) -> None:
    """The committed dev part is recorded as its folder, so `make reproduce` checks the report
    against that folder's manifest; a label would read as a folder that does not exist."""
    from readablestem.eval import reproduce

    out = tmp_path / "report.json"
    monkeypatch.setattr(eval_cli, "_default", lambda p: REPO / p)
    assert run(REPO / "data" / "dev-v2", "--limit", "1", "--out", str(out)) == 0
    dataset = json.loads(out.read_text(encoding="utf-8"))["dataset"]
    assert dataset["gold_dir"] == "data/dev-v2/dev"
    eval_dir = tmp_path / "data" / "eval"
    eval_dir.mkdir(parents=True)
    (eval_dir / "latest-image-pages.json").write_bytes(out.read_bytes())
    dev = tmp_path / "data" / "dev-v2" / "dev"
    dev.mkdir(parents=True)
    (dev / "manifest.json").write_bytes(
        (REPO / "data" / "dev-v2" / "dev" / "manifest.json").read_bytes()
    )
    assert reproduce.check_reports_use_this_gold(tmp_path).ok
    (dev / "manifest.json").write_text("{}", encoding="utf-8")  # a different gold
    assert not reproduce.check_reports_use_this_gold(tmp_path).ok

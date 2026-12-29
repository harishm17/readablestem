"""Proof sets and their pins: what is accepted, what stops the check, what is only reported."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from readablestem.cli import main as cli_main
from readablestem.proof import registry
from readablestem.proof.errors import ProofError

SHA = "a" * 64


def raw_set(**overrides) -> dict:
    data = {
        "schema_version": 1,
        "id": "x",
        "title": "A set",
        "held_out": False,
        "gold": {
            "dir": "data/gold",
            "manifest_sha256": SHA,
            "fetch": {
                "sections": [
                    {"book": "physics", "page": "p-1"},
                    {"book": "physics", "page": "p-2"},
                ],
            },
        },
        "bundle": "proof/bundles/x",
    }
    data.update(overrides)
    return data


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> Path:
    """A project root with one proof set, its gold set under `data/` and no recorded run."""
    gold = tmp_path / "data" / "gold"
    pages = gold / "openstax" / "physics"
    pages.mkdir(parents=True)
    listed = []
    for slug in ("p-1", "p-2"):
        page = pages / f"{slug}.jsonl"
        page.write_text(json.dumps({"book_slug": "physics", "page_slug": slug}) + "\n")
        listed.append(
            {
                "path": page.relative_to(gold).as_posix(),
                "sha256": hashlib.sha256(page.read_bytes()).hexdigest(),
            }
        )
    (gold / "manifest.json").write_text(json.dumps({"files": listed}))
    data = raw_set()
    data["gold"]["manifest_sha256"] = hashlib.sha256(
        (gold / "manifest.json").read_bytes()
    ).hexdigest()
    sets = tmp_path / "proof" / "sets"
    sets.mkdir(parents=True)
    (sets / "x.json").write_text(json.dumps(data), encoding="utf-8")
    (sets / "index.json").write_text(json.dumps({"default": "x"}), encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "readablestem"\n')
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schema_version": 2}, "schema_version"),
        ({"held_out": True}, "must pin its preregistration"),
    ],
)
def test_a_malformed_set_is_refused_with_a_reason(change, message):
    with pytest.raises(ProofError, match=message):
        registry.parse_set(raw_set(**change))


def test_a_changed_manifest_a_changed_file_and_an_extra_file_each_stop_the_check(project, capsys):
    def check() -> tuple[int, str, str]:
        code = cli_main.main(["proof", "--check"])
        said = capsys.readouterr()
        return code, said.out, said.err

    code, out, _ = check()
    assert code == 0 and "absent   recorded run" in out and "ok       gold files" in out

    book = project / "data" / "gold" / "openstax" / "physics"
    page = book / "p-1.jsonl"
    original = page.read_text()
    page.write_text(original + "\n")
    code, _, err = check()
    assert code == 3 and "changed or missing" in err
    page.write_text(original)

    (book / "extra.jsonl").write_text("{}\n")
    code, _, err = check()
    assert code == 3 and "not in the manifest" in err
    (book / "extra.jsonl").unlink()

    manifest = project / "data" / "gold" / "manifest.json"
    manifest.write_text(manifest.read_text() + " ")
    code, _, err = check()
    assert code == 3 and "gold manifest" in err and "gold files" not in err  # nothing else is read

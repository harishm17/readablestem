"""Proof sets and their pins: what is accepted, what stops a run, what is only reported."""

from __future__ import annotations

import pytest

from proof_support import make_project
from readablestem.proof import registry
from readablestem.proof.errors import PinMismatch, ProofError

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
                "date": "2026-10-06",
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


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schema_version": 2}, "schema_version"),
        ({"held_out": True}, "must pin its preregistration"),
        ({"tasks": ["document", "tables"]}, "tasks must come from"),
    ],
)
def test_a_malformed_set_is_refused_with_a_reason(change, message):
    with pytest.raises(ProofError, match=message):
        registry.parse_set(raw_set(**change))


def statuses(checks) -> dict[str, str]:
    return {c.name: c.status for c in checks}


def test_a_changed_manifest_a_changed_file_and_an_extra_file_are_each_found(tmp_path):
    root = make_project(tmp_path)
    pset = registry.resolve_set(root, None)
    gold = root / "data" / "gold"
    page = gold / "openstax" / "physics" / "p-1.jsonl"
    original = page.read_text()

    page.write_text(original + "\n")
    checks = registry.check_gold(gold, pset)
    assert statuses(checks)["gold files"] == "mismatch"
    with pytest.raises(PinMismatch, match="changed or missing"):
        registry.require_ok(checks)
    page.write_text(original)

    (gold / "openstax" / "physics" / "extra.jsonl").write_text("{}\n")
    assert "not in the manifest" in next(
        c.detail for c in registry.check_gold(gold, pset) if c.name == "gold files"
    )
    (gold / "openstax" / "physics" / "extra.jsonl").unlink()

    manifest = gold / "manifest.json"
    manifest.write_text(manifest.read_text() + " ")
    only = registry.check_gold(gold, pset)
    assert statuses(only) == {"gold manifest": "mismatch"}  # nothing else is trusted

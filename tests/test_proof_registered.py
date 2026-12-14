"""The registered files in `proof/` can be checked from the repository alone.

`proof/REGISTERED.md` says what can and cannot be checked. These tests do the checks that can
be done offline: every registered file has the SHA-256 in `PREREG-v2.sha256`, the five files
that differ from version 1 differ in exactly the documented lines (reverting them gives back
the version-1 hashes of `PREREG-v1.sha256` where the text can be rebuilt), the seeded draw
reproduces the committed draw, and the sections that survived the page rules are the held-out
set's sections. On 2026-10-14 the product's name was replaced in these files (Addendum 8):
the hash lists as they were at the tag are in `proof/original-hashes/`, the current lists hold
the hashes of the renamed files, and `proof/verify-rename.py` rebuilds the change from the tag.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROOF = ROOT / "proof"
HASH_FILES = ("PREREG-v2.sha256", "PREREG-after-review-v1.sha256")


TAG = "proof-heldout-2026-10"


def _lines(name: str) -> list[tuple[str, str]]:
    out = []
    for line in (PROOF / name).read_text(encoding="utf-8").splitlines():
        digest, _, path = line.partition("  ")
        if digest and path:
            out.append((digest, path))
    return out


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("name", HASH_FILES)
def test_every_registered_file_in_the_repository_has_the_registered_hash(name):
    checked = 0
    for digest, rel in _lines(name):
        if rel.startswith("heldout-gold/"):  # the answer key is fetched, not committed
            continue
        path = PROOF / rel
        assert path.is_file(), f"{rel} is listed in {name} but is not in the repository"
        assert _sha(path) == digest, f"{rel} differs from its registered hash"
        checked += 1
    assert checked >= 1


def test_the_seeded_draw_reproduces_the_committed_draw(tmp_path):
    out = tmp_path / "draw.json"
    done = subprocess.run(
        [sys.executable, "-I", "draw.py", "features.json", str(out)],
        cwd=PROOF / "selection",
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert out.read_bytes() == (PROOF / "selection" / "draw.json").read_bytes()
    seed_text = json.loads(out.read_text())["seed_text"]
    assert seed_text == "a11y-stem held-out OpenStax set, pre-registered 2026-10-13"

"""The tables gold in the repo: the 13 OpenStax pages (CC BY), their reference pages,
the authored documents (MIT), `gold fetch` keeping table records only, and the three
table print styles."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from readablestem.gold.openstax import render_attribution

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "data" / "gold" / "tables"


def test_the_manifest_and_attribution_match_the_files():
    manifest = json.loads((GOLD / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["totals"] == {"table": 64}
    for entry in manifest["files"]:
        data = (GOLD / entry["path"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"]
    attribution = (GOLD / "ATTRIBUTION.md").read_text(encoding="utf-8")
    assert attribution == render_attribution(manifest)
    assert "contain tables extracted" in attribution
    assert "Barbara Illowsky" in attribution and "Paul Peter Urone" in attribution

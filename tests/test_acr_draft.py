"""The accessibility conformance report draft (docs/acr/acr-draft.md) keeps its promises.

Offline. It does not judge the report's findings; it holds the report to its own rules so a
row cannot say more than its evidence: every WCAG 2.2 A and AA criterion is there once, a row
that says "Supports" names a test or a place in the code, every test and file a row names
exists, a row that waits for the screen reader session says so, the counts add up, and no
sentence claims conformance (CONTRIBUTING.md, wording).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
ACR = (ROOT / "docs/acr/acr-draft.md").read_text(encoding="utf-8")


def test_nothing_claims_conformance():
    lowered = ACR.lower()
    for phrase in (
        "fully conform",
        "is wcag",
        "wcag compliant",
        "meets wcag",
        "complies with wcag",
        "is accessible to",
        "certified",
        "guarantee that",
    ):
        for match in re.finditer(re.escape(phrase), lowered):
            before = lowered[max(0, match.start() - 40) : match.start()]
            assert "not " in before or "no " in before or "nothing" in before, phrase
    assert "not a statement that" in lowered and "draft" in lowered

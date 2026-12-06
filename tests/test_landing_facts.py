"""The public pages' numbers and licence wording agree with PROOF.md, the README and the eval
reports.

PROOF.md is written by `make proof` from the recorded held-out run (CI replays it and fails on
any difference), so it is the source of the registered numbers. The re-measurement numbers
are those of docs/results.md; the real-world, development, chemistry and handwriting numbers
are their own reports' (docs/eval-*.md). /limits states them all in prose and the landing page
a short summary; these tests fail when a page and those files drift, when a number that is not blind
is shown without saying so, and when a development number is not labelled as one.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from fixtures.web.support import WebEnv

ROOT = Path(__file__).resolve().parent.parent
PROOF = (ROOT / "PROOF.md").read_text(encoding="utf-8")
REALWORLD = (ROOT / "docs/eval-realworld.md").read_text(encoding="utf-8")
HANDWRITING = (ROOT / "docs/eval-handwriting.md").read_text(encoding="utf-8")


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text))


@pytest.fixture(scope="module")
def pages(tmp_path_factory) -> dict[str, str]:
    env = WebEnv(tmp_path_factory.mktemp("landing"))
    with env.running() as anon:
        return {path: anon.get(path).text for path in ("/", "/terms", "/limits")}


def test_the_landing_page_summarises_without_overclaiming(pages):
    landing = squash(pages["/"])
    # The newest registered held-out result is the one framing: level on what a listener hears,
    # drawn as two compact charts (web/proof_facts.py). The four measures and how each was
    # measured are on /limits and the comparison guide, behind one link; the earlier test
    # (chatbot ahead on exactly right) is history there, in PROOF.md and docs/results.md, not on
    # the landing page.
    assert 'class="proof-strip"' not in pages["/"] and 'class="proof-strip"' in pages["/limits"]
    assert 'class="proof-chart proof-chart-compact"' in pages["/"]
    assert "All results and other tools" in landing
    assert (
        "ReadableSTEM is level with the Opus chatbot on the main score (0.840 and 0.836)" in landing
    )
    assert "1,715 equations in 26 documents it had never seen" in landing
    assert "0.62 against 0.50" not in landing and "chatbot ahead" not in landing
    assert "beat" not in landing.lower().replace("beats", "")
    limits = squash(pages["/limits"])
    # The history stays on /limits as ReadableSTEM's own scores (Harish, 2026-11-04).
    assert "about half came out exactly right end to end (0.50)" in limits
    assert "against 0.62 for the chatbot" not in limits
    assert 'href="/guides/readablestem-mathpix-latexml">All results and other tools' in pages["/"]
    assert "about 5.6 things per page" in REALWORLD and "5.7 decisions per page" in HANDWRITING
    assert "**242**" in PROOF
    # Development numbers stay on /limits, labelled there.
    assert "0.735" not in landing and "development set" not in landing.lower()
    for claim in ("compliant", "conforms", "guarantee"):
        assert claim not in landing.lower(), claim


README = (ROOT / "README.md").read_text(encoding="utf-8")


RESULTS = (ROOT / "docs/results.md").read_text(encoding="utf-8")


def proof_cell(row_label: str) -> float:
    """First number after the label in a PROOF.md table row."""
    match = re.search(rf"^\|[^|]*{re.escape(row_label)}[^|]*\|\s*([0-9.]+)", PROOF, re.M)
    assert match, row_label
    return float(match.group(1))


def test_limits_remeasurement_matches_the_results_page_and_says_not_blind(pages):
    row = re.search(
        r"^\| Equations right, end to end \(primary\) \| ([0-9.]+) [^|]*\| \*\*([0-9.]+)\*\*",
        RESULTS,
        re.M,
    )
    assert row, "the re-measurement table of docs/results.md changed shape"
    registered, remeasured = row.groups()
    assert registered == f"{proof_cell('end_to_end_exact_lenient (all gold equations)'):.3f}"
    text = squash(pages["/limits"])
    assert f"{remeasured} of equations exactly right end to end, against {registered}" in text
    assert "not a blind result" in text
    assert "not a blind result" in RESULTS.lower() and "not a blind result" in README.lower()
    anchor = "#re-measurement-on-the-same-sections-2026-10-21-not-a-blind-result"
    assert "/docs/results.md" + anchor in pages["/limits"] and anchor in README
    assert "## Re-measurement on the same sections, 2026-10-21 (not a blind result)" in RESULTS

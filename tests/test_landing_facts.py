"""The public pages' numbers and licence wording agree with PROOF.md, the README and the eval
reports.

PROOF.md is written from the recorded held-out run (CI replays it at its tag and fails on
any difference), so it is the source of the registered numbers. The re-measurement, real-world,
development and chemistry numbers are those of docs/results.md; the handwriting numbers are
docs/eval-handwriting.md's, and the finished pages' are docs/eval-whole-pages.md's. /limits states
the finished-page tests and links the earlier results, and the landing page has a short summary;
these tests fail when a page and those files drift.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from fixtures.web.support import WebEnv

ROOT = Path(__file__).resolve().parent.parent
PROOF = (ROOT / "PROOF.md").read_text(encoding="utf-8")
HANDWRITING = (ROOT / "docs/eval-handwriting.md").read_text(encoding="utf-8")


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text))


@pytest.fixture(scope="module")
def pages(tmp_path_factory) -> dict[str, str]:
    env = WebEnv(tmp_path_factory.mktemp("landing"), feature_image_pages=True)
    with env.running() as anon:
        return {path: anon.get(path).text for path in ("/", "/terms", "/limits")}


def test_the_public_pages_state_the_finished_page_tests_as_the_report_does(pages):
    """The December tests lead: how many pages were wrong, who graded them, both comparisons with a
    chatbot, and how few of the errors the tool had asked about."""
    report = (ROOT / "docs/eval-whole-pages.md").read_text(encoding="utf-8")
    typed = re.search(r"^\| All six \| ([0-9]+ of [0-9]+) ", report, re.M)
    last = re.search(r"^\| 6 \| ([0-9]+ of [0-9]+) ", report, re.M)
    asked = re.search(r"decision stood on ([0-9]+) of the ([0-9]+) pages' serious errors", report)
    single = re.search(
        r"^\| \*\*85 single pages\*\*[^|]*\| ([0-9]+) [^|]*\| ([0-9]+) ", report, re.M
    )
    whole = re.search(
        r"^\| \*\*11 whole files of one course\*\*[^|]*\| ([0-9]+) [^|]*\| ([0-9]+) ", report, re.M
    )
    assert typed and last and asked and single and whole, "docs/eval-whole-pages.md changed shape"
    landing, limits = squash(pages["/"]), squash(pages["/limits"])
    # The landing page counts the pages without such an error, the others the pages with one.
    right = {}
    for key, found in (("all", typed[1]), ("last", last[1])):
        wrong, of = map(int, found.split(" of "))
        right[key] = f"{of - wrong} of {of}"
    assert right["all"] in landing and right["last"] in landing
    for text in (limits, squash(README)):
        assert typed[1] in text and last[1] in text
    for text in (landing, limits, squash(README)):
        assert "AI models" in text
        for claim in ("compliant", "guarantee", "never asks", " beats "):
            assert claim not in text.lower(), claim
    assert f"about {asked[1]} of those {asked[2]}" in limits
    assert f"85 single pages: {single[1]} with ReadableSTEM, {single[2]} with the chatbot" in limits
    assert f"85 pages in 11 whole files of one course: {whole[1]} and {whole[2]}" in limits
    assert "no clear difference" in limits


README = (ROOT / "README.md").read_text(encoding="utf-8")


RESULTS = (ROOT / "docs/results.md").read_text(encoding="utf-8")


def proof_cell(row_label: str) -> float:
    """First number after the label in a PROOF.md table row."""
    match = re.search(rf"^\|[^|]*{re.escape(row_label)}[^|]*\|\s*([0-9.]+)", PROOF, re.M)
    assert match, row_label
    return float(match.group(1))


def test_the_remeasurement_is_called_not_blind_wherever_it_is_reported():
    assert "not a blind result" in RESULTS.lower() and "not a blind result" in README.lower()
    anchor = "#re-measurement-on-the-same-sections-2026-10-21-not-a-blind-result"
    assert anchor in README
    assert "## Re-measurement on the same sections, 2026-10-21 (not a blind result)" in RESULTS


LICENCE_SENTENCE = (
    "The code is MIT. The hosted service links PyMuPDF, which is AGPL-3.0, so the service is "
    "offered under AGPL-3.0 terms"
)


def test_the_one_part_results_on_limits_match_their_reports_and_are_dated(pages):
    text = squash(pages["/limits"])
    assert "24 pages of real human handwriting (205 expressions, held-out)" in HANDWRITING
    assert "**0.566**" in HANDWRITING
    assert "an earlier version (October 2026) got 57% of the equations exactly right" in text
    assert "/docs/results.md" in pages["/limits"]


def test_licence_is_worded_the_same_way_everywhere(pages):
    assert "The code is MIT (" in README and "the service is offered under AGPL-3.0 terms" in README
    # The sentence is on the Terms page only; every footer carries a plain "open source" link
    # to it, and the demo notes link the source without repeating it (ADR 0003, addendum).
    footer = squash(pages["/"].split("<footer", 1)[1])
    assert "AGPL" not in footer
    assert 'href="/terms#open-source"' in pages["/"]
    assert LICENCE_SENTENCE in squash(pages["/terms"])
    assert 'id="open-source"' in pages["/terms"]
    note = squash((ROOT / "src/readablestem/web/demo/index.html").read_text(encoding="utf-8"))
    assert "The code is open source: source code on GitHub" in note
    assert "AGPL" not in note
    seo = (ROOT / "src/readablestem/web/seo.py").read_text(encoding="utf-8")
    assert "the code is MIT; the hosted service is offered" in seo
    assert '"under AGPL-3.0 terms"' in seo


def test_the_results_page_numbers_are_the_reports_numbers():
    """The numbers docs/results.md and the README quote from the held-out run are PROOF.md's."""
    readme = (ROOT / "docs" / "results.md").read_text(encoding="utf-8")
    brief = (ROOT / "README.md").read_text(encoding="utf-8")
    for shown in ("0.504", "0.961", "0.971", "1.76 required decisions"):
        assert shown in brief, shown
    proof = (ROOT / "PROOF.md").read_text(encoding="utf-8")
    pairs = {
        "0.504": "0.5037",  # ReadableSTEM, equations through the whole pipeline
        "0.622": "0.6216",  # the Opus chatbot
        "0.961": "0.9613",  # heading F1
        "0.971": "0.9710",  # figure judge pass rate
        "1.76 required decisions": "1.7624",
        "p = 0.0073 and 0.0088": "0.0073",
        "$36.21": None,
    }
    for shown, needle in pairs.items():
        assert shown in readme, shown
        if needle is not None:
            assert needle in proof, needle
    assert "0.0088" in proof and "higher by point estimate" in proof
    assert "make heldout-gold" in readme or "INTERIM-heldout-2026-10.md" in readme


def test_addendum_5_names_the_hash_of_the_committed_report():
    report = ROOT / "proof/interim/INTERIM-heldout-2026-10.md"
    digest = hashlib.sha256(report.read_bytes()).hexdigest()
    addendum = (ROOT / "proof" / "PREREGISTRATION-ADDENDUM-5.md").read_text(encoding="utf-8")
    assert digest in addendum

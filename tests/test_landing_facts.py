"""The public pages' numbers and licence wording agree with PROOF.md, the README and the eval
reports.

PROOF.md is written from the recorded held-out run (CI replays it at its tag and fails on
any difference), so it is the source of the registered numbers. The re-measurement, real-world,
development and chemistry numbers are those of docs/results.md; the handwriting numbers are
docs/eval-handwriting.md's, and the finished pages' are docs/eval-whole-pages.md's. /limits states
them all in prose and the landing page a short summary; these tests fail when a page and those files
drift, when a number that is not blind is shown without saying so, and when a development number is
not labelled as one.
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
    env = WebEnv(tmp_path_factory.mktemp("landing"))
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
    for text in (landing, limits, squash(README)):
        assert typed[1] in text and last[1] in text
        assert "No student and no" in text
        for claim in ("compliant", "guarantee", "never asks", " beats "):
            assert claim not in text.lower(), claim
    assert f"about {asked[1]} of those {asked[2]}" in limits
    assert f"{single[1]} of ReadableSTEM's and {single[2]} of the chatbot's" in limits
    assert f"in 11 whole files of one course, {whole[1]} and {whole[2]}" in limits
    assert "no clear difference in either of two tests" in limits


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


LICENCE_SENTENCE = (
    "The code is MIT. The hosted service links PyMuPDF, which is AGPL-3.0, so the service is "
    "offered under AGPL-3.0 terms"
)


def proof_field(name: str) -> str:
    match = re.search(rf"^\| {re.escape(name)} \| ([^|]+) \|", PROOF, re.M)
    assert match, name
    return match.group(1).strip()


def test_limits_first_registered_result_is_history_and_matches_proof_md(pages):
    text = squash(pages["/limits"])
    assert proof_field("Pipeline version") == "0.4.0"
    assert "version 0.4.0, October 2026" in text and "Earlier results, kept as history" in text
    assert proof_field("Run recorded on").startswith("2026-10")
    assert f"it found {round(proof_cell('detection_recall') * 100)}% of them" in text
    assert 0.45 <= proof_cell("end_to_end_exact_lenient (all gold equations)") <= 0.55
    # Earlier results are ReadableSTEM's own scores, no chatbot comparison (Harish, 2026-11-04).
    assert "about half came out exactly right end to end (0.50)" in text
    assert "against 0.62 for the chatbot" not in text
    equations_alone = float(re.search(r"^\| exact_lenient \| ([0-9.]+)", PROOF, re.M).group(1))  # type: ignore[union-attr]
    assert 0.62 <= equations_alone <= 0.71 and "about two in three were right (0.68)" in text
    assert f"Headings: F1 {proof_cell('heading F1'):.2f}" in text
    assert f"{round(proof_cell('judge_pass_rate') * 100)}% passed a model judge" in text


def test_the_other_results_match_their_reports_and_development_is_labelled(pages):
    text = squash(pages["/limits"])
    # Real-world held-out part (docs/results.md, "Earlier held-out").
    results = squash(RESULTS)
    assert "15 held-out papers (71 pages, 1,826 gold equations" in results
    assert "0.583" in results and "on Opus 0.641" in results and "on Haiku 0.641" in results
    assert "15 arXiv papers, 71 pages, 1,826 equations" in text
    assert "0.58 of equations exactly right end to end." in text and "against 0.64" not in text
    # Development baseline: labelled as development, never as held out.
    assert "0.735" in results and "0.675" in results
    assert "0.764" in results and "Opus 0.784" in results
    assert "Development set, not held out (25 arXiv papers, 114 pages, 2,350 equations" in text
    assert "0.735 exactly right end to end." in text
    assert "against 0.675" not in text and "0.764 against 0.784" not in text
    # Chemistry and handwriting.
    assert "**211 (0.560)**" in results and "377 gold equations, 5 sections" in results
    assert "5 OpenStax chemistry sections, 377 equations): 0.56 right as chemistry" in text
    assert "24 pages of real human handwriting (205 expressions, held-out)" in HANDWRITING
    assert "**0.566**" in HANDWRITING
    assert "Handwriting, held out (24 pages, 205 expressions): 0.57" in text


def test_licence_is_worded_the_same_way_everywhere(pages):
    assert "The code is MIT (" in README and "the service is offered under AGPL-3.0 terms" in README
    # The sentence is on the Terms page only; every footer carries a plain "Open source" link
    # to it, and the demo notes link the source without repeating it (ADR 0003, addendum).
    footer = squash(pages["/"].split("<footer", 1)[1])
    assert "AGPL" not in footer
    assert '<a href="/terms#open-source">Open source</a>' in pages["/"]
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

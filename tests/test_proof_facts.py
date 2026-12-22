"""The proof numbers on the landing page and /limits come from the registered fresh5 report once
(web/proof_facts.py): the committed snapshot equals what the report says now, each fact names
its count and links to how it was measured, no fact says one tool beats another, a result file is
shown as run under the live service's settings only when its stamp says so, and the figures the
retired scorer made appear on no public page. The numbers the README and docs/results.md quote from
the held-out run are PROOF.md's, and the interim report is the registered file."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import pytest

from fixtures.web.support import WebEnv
from readablestem.web import offices, proof_facts

ROOT = Path(__file__).resolve().parent.parent


def test_the_snapshot_is_what_the_report_says_now():
    parsed = proof_facts.parse(proof_facts.REPORT.read_text(encoding="utf-8"))
    snapshot = json.loads(proof_facts.SNAPSHOT.read_text(encoding="utf-8"))
    assert snapshot == asdict(parsed), (
        "the fresh5 report changed: run `uv run python -m readablestem.web.proof_facts`"
    )


def test_a_result_file_is_called_the_live_settings_only_when_its_stamp_is_the_profile():
    # The fresh5 file predates the stamp: it says its settings were not recorded.
    unstamped = proof_facts.load().settings_line
    assert "did not record its settings" in unstamped and "live service uses" not in unstamped
    # A stamp equal to the profile's hash earns the sentence; a different one is refused.
    stamped = proof_facts.settings_line({"profile_sha256": "abc"}, "0.6.0", "2026-12-01", "abc")
    assert "the settings the live service uses" in stamped and "0.6.0" in stamped
    with pytest.raises(ValueError, match="not the production profile"):
        proof_facts.settings_line({"profile_sha256": "other"}, "0.6.0", "2026-12-01", "abc")


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    env = WebEnv(tmp_path_factory.mktemp("proof-strip"))
    with env.running() as anon:
        paths = ("/", "/limits", "/security", "/for-accessibility-offices", offices.SUMMARY_PATH)
        return {path: anon.get(path).text for path in paths}


def test_no_public_page_or_results_summary_states_a_retired_figure(pages):
    results = (ROOT / "docs/results.md").read_text(encoding="utf-8")
    summary = results[results.index("## Latest registered result: fresh5") :]
    summary = summary[: summary.index("\n## ", 10)]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    brief = readme[readme.index("## Results") : readme.index("## How it works")]
    vendor = (ROOT / "docs/vendor-information.md").read_text("utf-8")
    texts = [*pages.values(), summary, brief, vendor]
    for text in texts:
        for figure in proof_facts.RETIRED:
            assert figure not in text, figure
        assert " of 78" not in text and "42 of 78" not in text
    assert "settings the live service uses" not in pages["/limits"]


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

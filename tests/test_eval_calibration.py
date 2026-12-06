"""Judge calibration: kappa, bootstrap CI, labels in and out, bias probes."""

from __future__ import annotations

import pytest

from readablestem.eval import calibration as cal
from readablestem.models.fake import FakeVisionClient
from test_eval_support import figure, settings

# Wikipedia's worked example for Cohen's kappa (50 proposals, two readers):
# both yes 20, A yes / B no 5, A no / B yes 10, both no 15 -> p_o 0.7, p_e 0.5, kappa 0.4.
WIKI = [(True, True)] * 20 + [(True, False)] * 5 + [(False, True)] * 10 + [(False, False)] * 15


def test_kappa_matches_the_textbook_example():
    assert cal.cohen_kappa(WIKI) == pytest.approx(0.4)
    assert cal.raw_agreement(WIKI) == pytest.approx(0.7)
    assert cal.confusion(WIKI) == {
        "judge_pass_human_pass": 20,
        "judge_pass_human_fail": 5,
        "judge_fail_human_pass": 10,
        "judge_fail_human_fail": 15,
    }


def judged_rows():
    return [
        {"id": "a", "judge_outcome": "judged", "judge_pass": True, "candidate_alt": "A \u00d7"},
        {"id": "b", "judge_outcome": "judged", "judge_pass": False, "candidate_alt": "B"},
        {"id": "c", "judge_outcome": "judged", "judge_pass": True, "candidate_alt": "C"},
        {"id": "d", "judge_outcome": "no_proposal", "judge_pass": None},
    ]


def test_agreement_report_joins_on_id_and_skips_unusable_rows():
    judged = {r["id"]: r for r in judged_rows()}
    labels = {"a": True, "b": True, "c": None, "d": False, "zzz": True}
    report = cal.agreement_report(judged, labels, n_boot=200, seed=1)
    assert report["n"] == 2  # a and b; c unlabelled, d has no verdict, zzz unknown
    assert report["unlabelled"] == 1
    assert report["labels_without_judgement"] == 2
    assert report["raw_agreement"] == 0.5
    assert report["disagreements"] == ["b"]
    assert report["confusion"]["judge_fail_human_pass"] == 1
    text = cal.format_agreement(report)
    assert "Cohen's kappa" in text and "| judge pass | 1 | 0 |" in text


# -------------------------------------------------------------------------- probes


def figures():
    return [
        figure("p", 0, "A ball on a ramp.", "Figure 1"),
        figure("p", 1, "A graph of speed against time.", "Figure 2"),
        figure("p", 2, "", "Figure 3"),  # no reference: not a probe figure
        figure("p", 3, "A car on a road.", "Figure 4"),
    ]


def length_biased_judge(request):
    """Grades by length, the failure the verbose probe exists to catch."""
    candidate = request.context_text.split("<candidate>\n", 1)[1].split("\n</candidate>")[0]
    reference = request.context_text.split("<reference>\n", 1)[1].split("\n</reference>")[0]
    shares = any(word in candidate for word in [w for w in reference.split() if len(w) > 3][:2])
    return {
        "conveys_key_information": shares,
        "factual_error": False,
        "score": min(5, 1 + len(candidate) // 15) if shares else 1,
        "confidence": 0.9,
    }


def test_probes_expose_length_bias_and_check_expected_outcomes():
    client = FakeVisionClient(responders={"judge": length_biased_judge})
    report, items = cal.run_probes(cal.probe_figures(figures()), client=client, settings=settings())
    assert report["complete"] and report["n"] == 12
    probes = report["probes"]
    assert probes["reference"]["as_expected_rate"] == 1.0
    assert probes["empty"]["as_expected_rate"] == 1.0
    assert probes["irrelevant"]["as_expected_rate"] == 1.0
    assert report["length_bias"]["mean_score_delta"] > 1  # verbose scored higher
    assert report["length_bias"]["length_ratio"] > 2
    assert {i["probe"] for i in items} == set(cal.PROBES)
    assert all(r.step == "judge" and r.images == [] for r in client.requests)
    text = cal.format_probes(report)
    assert "| verbose | pass |" in text and "Length bias" in text


def probe_item(fid, probe, passed, score, chars, cut=False):
    return {
        "id": fid,
        "probe": probe,
        "judge_pass": passed,
        "judge_score": score,
        "candidate_chars": chars,
        "cut": cut,
    }

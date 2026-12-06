"""Eval metrics of the second automated check: figure flag rate and agreement with the
judge, equation shadow AUROC against exact_lenient, and the added cost (offline, with
the real figure and equation steps, FakeVisionClient and FakeVerifier)."""

from __future__ import annotations

import pytest

from readablestem.eval import pipeline_eval as pe
from readablestem.eval import verifier_metrics as vm
from test_eval_support import (
    FakeMedia,
    settings,
)
from test_steps_support import use_fallback_router

DATE = "2026-10-08"


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


def config(gold, task, client) -> pe.EvalConfig:
    return pe.EvalConfig(
        task=task,
        settings=settings(),
        client=client,
        media=FakeMedia(),
        date=DATE,
        gold_dir=gold,
        client_label="fake",
        gold_label="gold",
    )


# --------------------------------------------------------------------------- helpers


def test_auroc_and_kappa():
    assert vm.auroc([(0.9, True), (0.1, False)]) == 1.0
    assert vm.auroc([(0.1, True), (0.9, False)]) == 0.0
    assert vm.auroc([(0.5, True), (0.5, False)]) == 0.5
    assert vm.auroc([(0.5, True)]) is None
    assert vm.kappa([(True, True), (False, False)]) == 1.0
    assert vm.kappa([(True, True), (True, True)]) is None
    assert vm.kappa([(True, False), (False, True)]) == -1.0


# --------------------------------------------------------------------------- figures


def judge_responder(request):
    """Fake judge: passes a candidate that mentions 'ramp', fails anything else."""
    candidate = request.context_text.split("<candidate>", 1)[1].split("</candidate>", 1)[0]
    ok = "ramp" in candidate
    return {
        "conveys_key_information": ok,
        "factual_error": not ok,
        "score": 5 if ok else 2,
        "confidence": 0.8,
    }

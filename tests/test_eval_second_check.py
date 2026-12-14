"""Eval metrics of the second automated check: figure flag rate and agreement with the
judge, equation shadow AUROC against exact_lenient, and the added cost (offline, with
the real figure and equation steps, FakeVisionClient and FakeVerifier)."""

from __future__ import annotations

from readablestem.eval import verifier_metrics as vm

# --------------------------------------------------------------------------- helpers


def test_auroc_and_kappa():
    assert vm.auroc([(0.9, True), (0.1, False)]) == 1.0
    assert vm.auroc([(0.1, True), (0.9, False)]) == 0.0
    assert vm.auroc([(0.5, True), (0.5, False)]) == 0.5
    assert vm.auroc([(0.5, True)]) is None
    assert vm.kappa([(True, True), (False, False)]) == 1.0
    assert vm.kappa([(True, True), (True, True)]) is None
    assert vm.kappa([(True, False), (False, True)]) == -1.0

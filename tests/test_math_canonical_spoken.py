"""The spoken-equal scorer: LaTeX that prints alike is spoken alike, and nothing that prints
differently becomes equal.

`scripts/rw_spoken.py` scores the primary of fresh5; `math_canonical.speakable_latex` writes each
print one way before the speech rules read it. The pairs are modelled on the classes found in the
recorded dev, fresh2-4 and held-out scores (synthetic, not copied from any paper).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from readablestem.pipeline import math_canonical as mc

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


spoken = _script("rw_spoken")


def right(pred: str, gold: str) -> bool:
    return spoken.spoken_exact(pred, gold, False)


# (gold, prediction): the same print, spelled two ways.
SAME_PRINT = [
    # upright words: spelled out against read as a word
    (r"\Gamma_\mathrm{in}", r"\Gamma_\text{in}"),
    (r"\sigma = 0.1~\text{min}(d)", r"\sigma = 0.1\ \min(d)"),
    # the rest of the recorded classes
    (r"N_{j \backslash 0}", r"N_{j\setminus 0}"),
    (r"u_\theta '", r"u'_\theta"),
    # maths in text, between single or doubled dollars
    (r"\text{if $x^2$ is odd}", r"\text{if $$x^2$$ is odd}"),
]


@pytest.mark.parametrize(("gold", "pred"), SAME_PRINT)
def test_same_print_is_right(gold: str, pred: str) -> None:
    assert right(pred, gold)
    assert right(gold, pred)


# (gold, prediction): prints differently, so a reading like this is wrong.
DIFFERENT_PRINT = [
    (r"\theta_{\min}", r"\theta_{\max}"),
    # scripts: where a script sits, which script, how many primes
    (r"x^{*}", r"x*"),
    (r"-2/3", r"-\frac{2}{3}"),
]


@pytest.mark.parametrize(("gold", "pred"), DIFFERENT_PRINT)
def test_different_print_is_not_right(gold: str, pred: str) -> None:
    assert not right(pred, gold)
    assert not right(gold, pred)


def test_unreadable_never_matches() -> None:
    assert not right(r"\frac{", r"\frac{")


@pytest.mark.parametrize(
    "latex",
    [
        r"\mathrm{ab}" * 5000,
        r"\\[" * 3000,
    ],
    ids=["mathrm", "rows"],
)
def test_speakable_latex_is_linear(latex: str) -> None:
    import time

    start = time.perf_counter()
    mc.speakable_latex(latex)
    assert time.perf_counter() - start < 1.0

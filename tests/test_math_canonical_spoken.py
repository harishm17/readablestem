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


# (gold, prediction): prints differently, so a reading like this is wrong.
DIFFERENT_PRINT = [
    (r"\theta_{\min}", r"\theta_{\max}"),
    # scripts: where a script sits, which script, how many primes
    (r"x^{2}", r"x2"),
    (r"-2/3", r"-\frac{2}{3}"),
]


@pytest.mark.parametrize(("gold", "pred"), DIFFERENT_PRINT)
def test_different_print_is_not_right(gold: str, pred: str) -> None:
    assert not right(pred, gold)
    assert not right(gold, pred)


def test_unreadable_never_matches() -> None:
    assert not right(r"\frac{", r"\frac{")

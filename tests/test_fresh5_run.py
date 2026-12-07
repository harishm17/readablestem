"""The fresh5 parts of `scripts/realworld_run.py`: the registered arms and settings, offline."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


run = _script("realworld_run")


@pytest.fixture(autouse=True)
def _restore_environment():
    """The runner writes the registered settings into os.environ (as it must, for the
    pipeline it starts); put the environment back after each test so no later test in the
    same worker sees them (FEATURE_NOTATION_MEMORY leaking turned the courses pages on)."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


def test_answers_shared_by_two_runs_are_counted_once(tmp_path) -> None:
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    a.write_text('{"k": "1", "call": {"cost_usd": 0.5}}\n{"k": "2", "call": {"cost_usd": 0.25}}\n')
    b.write_text('{"k": "1", "call": {"cost_usd": 0.5}}\n{"k": "3", "call": {"cost_usd": 1.0}}\n')
    assert run.answers_spent([a, b, tmp_path / "missing.jsonl"]) == pytest.approx(1.75)

"""scripts/eval_guard.py: a model or prompt change needs its eval report."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("eval_guard", ROOT / "scripts" / "eval_guard.py")
assert _spec and _spec.loader
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

CONFIG = """
MAIN_MODEL = "gpt-6.1-sol"
ANTHROPIC_MAIN_MODEL = "claude-opus-5-5"  # production
class Settings:
    anthropic_cheap_model: str = ANTHROPIC_CHEAP_MODEL
    claude_check_model: str = "claude-sonnet-5-5"
    page_math_model: str | None = None
    retries: int = 3
"""
PROMPT = "src/readablestem/models/prompts/equation.md"
CFG = "src/readablestem/config.py"
STEP = "src/readablestem/pipeline/equation_step.py"
RECORD = "data/eval/burden-corpus.json"
STEP_SOURCE = '''
"""Reads an equation."""
SKIP_ESCALATION_FROM = 0.80
LOOSE = 3


def _fix(confidence):
    """Accept it or ask."""
    return Status.ACCEPTED if confidence >= SKIP_ESCALATION_FROM else Status.NEEDS_REVIEW


def _helper(x):
    return x + LOOSE
'''


def test_prompt_change_without_report_fails_and_points_to_docs() -> None:
    code, lines = guard.check([PROMPT], "", "")
    text = "\n".join(lines)
    assert code == 1
    assert "latest-equations.json" in text and "latest-document.json" in text
    assert "How to rerun" in text and "eval-unchanged" in text and "Eval-Unchanged:" in text


def test_label_waives_with_a_visible_note() -> None:
    code, lines = guard.check([PROMPT], "", "", labels=["bug", "Eval-Unchanged"])
    assert code == 0
    assert "waived by label eval-unchanged" in lines[0]
    assert "latest-equations.json" in "\n".join(lines)


def test_trailer_waives_only_with_a_reason() -> None:
    ok = "Fix typo\n\nbody\n\nEval-Unchanged: whitespace in a comment line of the prompt\n"
    code, lines = guard.check([PROMPT], "", "", commit_messages=["other", ok])
    assert code == 0 and "whitespace in a comment" in lines[0]
    assert guard.check([PROMPT], "", "", commit_messages=["x\n\nEval-Unchanged:\n"])[0] == 1
    assert guard.check([PROMPT], "", "", labels=["eval"], commit_messages=["no trailer"])[0] == 1


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    files = (
        (CFG, CONFIG),
        (PROMPT, "ask\n"),
        ("data/eval/latest-equations.json", "{}"),
        (STEP, STEP_SOURCE),
        (RECORD, "{}"),
    )
    for rel, text in files:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "switch", "-q", "-c", "topic")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_main_model_constant_change_in_a_real_repository(repo: Path) -> None:
    (repo / CFG).write_text(CONFIG.replace("gpt-6.1-sol", "gpt-6.2-sol"))
    _git(repo, "commit", "-qam", "bump the OpenAI model")
    assert guard.main(["--base", "main"]) == 1


def test_an_acceptance_constant_needs_the_replay_record(repo: Path, capsys) -> None:
    """A rule that decides what is accepted moves no model and no prompt; the guard still
    wants the record of the replay, and a change that is no rule needs nothing."""
    (repo / STEP).write_text(STEP_SOURCE.replace("0.80", "0.75"))
    _git(repo, "commit", "-qam", "accept from 0.75")
    assert guard.main(["--base", "main"]) == 1
    assert (
        "burden-corpus.json: acceptance rule pipeline/equation_step.py: SKIP_ESCALATION_FROM"
        in (capsys.readouterr().out)
    )

    (repo / RECORD).write_text('{"made": "again"}')
    _git(repo, "commit", "-qam", "re-make the record")
    assert guard.main(["--base", "main"]) == 0

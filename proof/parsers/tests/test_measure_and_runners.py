"""Process measurement and the shape of each arm's command. Nothing here needs a parser."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from parsers_bench import arms, measure, runners
from parsers_bench.arms import ARMS


def test_a_clean_exit_is_ok_and_its_output_goes_to_the_log(tmp_path: Path) -> None:
    log = tmp_path / "tool.log"
    result = measure.run_measured(
        [sys.executable, "-c", "print('hello')"], env={}, log_path=log, timeout_seconds=30
    )
    assert result.status == "ok"
    assert result.exit_code == 0
    assert log.read_text().strip() == "hello"
    assert result.wall_seconds > 0
    assert result.max_rss_kb > 1000


def test_a_nonzero_exit_is_crashed(tmp_path: Path) -> None:
    result = measure.run_measured(
        [sys.executable, "-c", "raise SystemExit(3)"],
        env={},
        log_path=tmp_path / "l",
        timeout_seconds=30,
    )
    assert (result.status, result.exit_code) == ("crashed", 3)


def test_a_run_past_the_limit_is_killed_and_reported_as_timeout(tmp_path: Path) -> None:
    result = measure.run_measured(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        env={},
        log_path=tmp_path / "l",
        timeout_seconds=0.5,
    )
    assert result.status == "timeout"
    assert result.exit_code is None
    assert result.wall_seconds < 10


@pytest.mark.parametrize("arm_id", ["docling", "mineru-basic", "pymupdf4llm"])
def test_commands_use_the_arms_own_environment_and_write_into_native(arm_id: str) -> None:
    arm = ARMS[arm_id]
    native = Path("/scratch/native")
    argv, env = runners.command(arm, Path("/in/page.pdf"), native)
    assert argv[0].startswith(str(arm.env_dir / "bin"))
    assert any(str(native) in part for part in argv)
    assert "/in/page.pdf" in argv
    assert all(isinstance(v, str) for v in env.values())


def test_docling_formula_arm_differs_from_default_by_one_switch() -> None:
    plain, _ = runners.command(ARMS["docling"], Path("/in/p.pdf"), Path("/n"))
    formula, _ = runners.command(ARMS["docling-formula"], Path("/in/p.pdf"), Path("/n"))
    assert [a for a in formula if a not in plain] == ["--enrich-formula"]


def test_mineru_runs_the_basic_tier() -> None:
    argv, _ = runners.command(ARMS["mineru-basic"], Path("/in/p.pdf"), Path("/n"))
    assert argv[argv.index("--tier") + 1] == "basic"


def test_an_arm_that_does_not_run_has_no_runner() -> None:
    assert "marker" not in ARMS
    with pytest.raises(SystemExit, match="not run"):
        arms.get("marker")


def test_a_missing_environment_stops_before_anything_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARSERS_ENVS", str(tmp_path / "no-envs"))
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    with pytest.raises(SystemExit, match="environment is missing"):
        runners.run_arm(ARMS["pymupdf4llm"], pdf, tmp_path / "run", section="s")

"""Screen-reader speech oracle (`eval.speech_oracle`, `scripts/screenreader_speech.py`).

The pure parts (comparison, diff, classes, aggregates, input adapters) run anywhere. The tests
that speak MathML need MathCAT and Speech Rule Engine, built by
`scripts/speech_oracles/build.sh`; they skip, with the build command, when those are absent.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from readablestem.eval import speech_oracle as so

ROOT = Path(__file__).resolve().parents[1]
NS = 'xmlns="http://www.w3.org/1998/Math/MathML"'

needs_mathcat = pytest.mark.skipif(
    "mathcat" in so.missing_engines(), reason=f"MathCAT not built: run {so.BUILD_SCRIPT}"
)
needs_sre = pytest.mark.skipif(
    "sre" in so.missing_engines(), reason=f"SRE not installed: run {so.BUILD_SCRIPT}"
)


def math(body: str) -> str:
    return f"<math {NS}>{body}</math>"


WATER_MI = math(
    '<msub><mi mathvariant="normal">H</mi><mn>2</mn></msub><mi mathvariant="normal">O</mi>'
)
HALF = math("<mfrac><mn>1</mn><mn>2</mn></mfrac>")
THIRD = math("<mfrac><mn>1</mn><mn>3</mn></mfrac>")
ROOT2 = math("<msqrt><mn>2</mn></msqrt>")
SQUARED = math("<msup><mi>x</mi><mn>2</mn></msup>")
TABLE = math("<mtable><mtr><mtd><mn>1</mn></mtd></mtr><mtr><mtd><mn>2</mn></mtd></mtr></mtable>")
BROKEN = "<math><mi>"


# ------------------------------------------------------------------- with the real engines


@needs_mathcat
def test_mathcat_reports_unparseable_mathml_as_an_error_not_a_crash() -> None:
    reading = so.read_all([BROKEN, HALF], ["mathcat:ClearSpeak"])[BROKEN]
    assert "mathcat" in reading.errors and not reading.speech


def test_held_out_and_sealed_gold_are_refused(monkeypatch, tmp_path: Path, capsys) -> None:
    from readablestem.core.paths import cache_dir

    sealed = cache_dir("dev-v2", "check-abc")
    assert so.protected_gold(sealed)
    assert so.protected_gold(tmp_path) is None
    spec = importlib.util.spec_from_file_location(
        "screenreader_speech", ROOT / "scripts" / "screenreader_speech.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    items = tmp_path / "items.jsonl"
    items.write_text("")
    assert module.main(["--items", str(items), "--gold", str(sealed)]) == 2
    assert "error:" in capsys.readouterr().err


def test_a_failing_engine_names_no_input(monkeypatch) -> None:
    import subprocess

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 3, "", "bad <math>secret</math>")

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError) as err:
        so._run(["/x/engine"], [{"id": "0", "mathml": "<math>secret</math>"}])
    assert "secret" not in str(err.value) and "exit code 3" in str(err.value)

    def slow(cmd, **kwargs):
        assert kwargs["timeout"] == so.RUN_TIMEOUT
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(so.subprocess, "run", slow)
    with pytest.raises(RuntimeError, match="timed out"):
        so._run(["/x/engine"], [])

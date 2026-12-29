"""What a student's screen reader says for a formula of ours (docs/output.md, "Shape for screen
readers").

A student does not hear our speech strings (`pipeline.speech`): their screen reader reads the
MathML in the page. NVDA and JAWS speak it with MathCAT, MathJax and ChromeVox with Speech Rule
Engine (SRE). This runs MathML through both. VoiceOver is not covered.

    uv run python scripts/screenreader_speech.py '<math>...</math>'

`tests/test_screenreader_shape.py` reads the engines through this file. Build them once with
`scripts/speech_oracles/build.sh`; without them this says so and prints no reading.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = "scripts/speech_oracles/build.sh"
# Seconds one engine process may take for a whole batch before it is killed.
RUN_TIMEOUT = 900

MATHCAT_STYLES = ("ClearSpeak", "SimpleSpeak")
SRE_STYLES = ("clearspeak", "mathspeak")
ENGINES = tuple(f"mathcat:{s}" for s in MATHCAT_STYLES) + tuple(f"sre:{s}" for s in SRE_STYLES)


def oracle_dir() -> Path:
    """Where `build.sh` puts the engines; `SPEECH_ORACLES_DIR` moves it."""
    return Path(os.environ.get("SPEECH_ORACLES_DIR") or REPO / ".local" / "speech-oracles")


def _mathcat_paths() -> tuple[Path, Path]:
    root = oracle_dir()
    return root / "mathcat-batch", root / "MathCAT" / "Rules"


def _sre_paths() -> tuple[Path, Path]:
    root = oracle_dir()
    return root / "sre", REPO / "scripts/speech_oracles/sre_batch.js"


def missing_engines() -> dict[str, str]:
    """Engine family -> why it cannot run here; empty when both can."""
    out: dict[str, str] = {}
    binary, rules = _mathcat_paths()
    if not binary.is_file() or not rules.is_dir():
        out["mathcat"] = f"MathCAT is not built ({binary}); run {BUILD_SCRIPT}"
    sre_dir, script = _sre_paths()
    if not (sre_dir / "node_modules" / "speech-rule-engine").is_dir() or not script.is_file():
        out["sre"] = f"Speech Rule Engine is not installed in {sre_dir}; run {BUILD_SCRIPT}"
    elif subprocess.run(["node", "--version"], capture_output=True, check=False).returncode != 0:
        out["sre"] = "node is not on PATH (Speech Rule Engine needs it)"
    return out


def available_engines() -> tuple[str, ...]:
    gone = missing_engines()
    return tuple(e for e in ENGINES if e.split(":")[0] not in gone)


def skip_message() -> str | None:
    """A clear sentence when nothing can run, a partial note when one engine is missing."""
    gone = missing_engines()
    if not gone:
        return None
    lines = list(gone.values())
    if len(gone) == 2:
        return "speech oracles skipped: " + "; ".join(lines)
    return "one speech oracle skipped: " + lines[0]


# ================================================================================= engines


def _run(cmd: Sequence[str], rows: Sequence[Mapping[str, str]]) -> list[dict]:
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    name = Path(cmd[0]).name
    try:
        proc = subprocess.run(
            list(cmd),
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=RUN_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{name} timed out after {RUN_TIMEOUT} s") from None
    if proc.returncode != 0:
        # stderr can quote the input, and the input is document content: say only what failed.
        raise RuntimeError(f"{name} failed with exit code {proc.returncode}")
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def speak_mathcat(mathml: Sequence[str]) -> list[dict]:
    """MathCAT, one result per input: {speech: {style: text}, chemistry: bool, error}."""
    binary, rules = _mathcat_paths()
    rows = [{"id": str(i), "mathml": m} for i, m in enumerate(mathml)]
    out = _run([str(binary), str(rules)], rows)
    if len(out) != len(rows):
        raise RuntimeError("MathCAT returned a different number of results than it was given")
    return out


def speak_sre(mathml: Sequence[str]) -> list[dict]:
    """Speech Rule Engine, one result per input: {speech: {domain: text}, error}."""
    sre_dir, script = _sre_paths()
    rows = [{"id": str(i), "mathml": m} for i, m in enumerate(mathml)]
    out = _run(["node", str(script), str(sre_dir)], rows)
    if len(out) != len(rows):
        raise RuntimeError("SRE returned a different number of results than it was given")
    return out


@dataclass
class Reading:
    """One MathML, as every available engine says it."""

    speech: dict[str, str] = field(default_factory=dict)  # engine -> text
    errors: dict[str, str] = field(default_factory=dict)  # engine family -> message
    chemistry: bool | None = None  # MathCAT recognised chemistry (None: MathCAT not run)


def read_all(mathml: Iterable[str], engines: Sequence[str] | None = None) -> dict[str, Reading]:
    """Speak each distinct MathML once. Returns {mathml: Reading}."""
    wanted = tuple(engines) if engines is not None else available_engines()
    distinct = list(dict.fromkeys(mathml))
    readings = {m: Reading() for m in distinct}
    if not distinct:
        return readings
    if any(e.startswith("mathcat:") for e in wanted):
        for m, result in zip(distinct, speak_mathcat(distinct), strict=True):
            r = readings[m]
            r.chemistry = bool(result.get("chemistry"))
            if result.get("error"):
                r.errors["mathcat"] = _first_line(result["error"])
            for style, text in (result.get("speech") or {}).items():
                if f"mathcat:{style}" in wanted:
                    r.speech[f"mathcat:{style}"] = text
    if any(e.startswith("sre:") for e in wanted):
        for m, result in zip(distinct, speak_sre(distinct), strict=True):
            r = readings[m]
            if result.get("error"):
                r.errors["sre"] = _first_line(result["error"])
            for style, text in (result.get("speech") or {}).items():
                if f"sre:{style}" in wanted:
                    r.speech[f"sre:{style}"] = text
    return readings


def _first_line(text: str) -> str:
    """An engine's error message without the input it quotes (the MathML, from its first `<`)."""
    lines = text.strip().splitlines()
    head = lines[0].split("<", 1)[0].strip() if lines else ""
    return head[:80] or "error"


_PAUSES = re.compile(r"[,.;:]")
_SPACES = re.compile(r"\s+")


def normalise(speech: str) -> str:
    """Speech compared as words: case, pauses and spacing do not make two readings different."""
    return _SPACES.sub(" ", _PAUSES.sub(" ", speech.lower())).strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mathml", help="the expression to speak")
    args = parser.parse_args(argv)
    note = skip_message()
    if note:
        print(note, file=sys.stderr)
    engines = available_engines()
    if not engines:
        return 0
    reading = read_all([args.mathml], engines)[args.mathml]
    for engine, text in reading.speech.items():
        print(f"{engine}: {text}")
    print(f"MathCAT recognised chemistry: {reading.chemistry}")
    for family, message in reading.errors.items():
        print(f"{family} error: {message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

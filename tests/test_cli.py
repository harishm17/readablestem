"""CLI smoke tests (offline)."""

from __future__ import annotations

import subprocess
import sys


def test_help_loads_none_of_the_program():
    """`--help` answers at once: the libraries of a conversion and of the web app are loaded by
    the command that uses them, not to print its name."""
    code = (
        "import sys; from readablestem.cli.main import build_parser; build_parser().format_help();"
        "print(*sorted({m.split('.')[0] for m in sys.modules}))"
    )
    loaded = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.split()
    assert not {"pymupdf", "numpy", "pydantic", "sqlalchemy", "fastapi"} & set(loaded)

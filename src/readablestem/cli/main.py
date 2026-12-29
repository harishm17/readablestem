"""Command line: `readablestem --help` lists the commands.

Default paths (`.cache/openstax`, `proof/`) are resolved against the project root: the
nearest parent of the working directory whose pyproject.toml names this project. Outside
a checkout they fall back to the working directory.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from readablestem.cli import convert, demo, eval_cli, ops, serve
from readablestem.cli import export as export_cli
from readablestem.cli import proof as proof_cli
from readablestem.cli.args import error as _error
from readablestem.pipeline.version import PIPELINE_VERSION

_PROJECT_NAME_LINE = 'name = "readablestem"'


def names_this_project(pyproject_text: str) -> bool:
    return _PROJECT_NAME_LINE in pyproject_text


def project_root(start: Path | None = None) -> Path:
    """Nearest directory at or above `start` (default: cwd) holding this project's pyproject."""
    here = (start or Path.cwd()).resolve()
    for directory in (here, *here.parents):
        pyproject = directory / "pyproject.toml"
        if pyproject.is_file() and names_this_project(pyproject.read_text(encoding="utf-8")):
            return directory
    return here


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="readablestem", description=__doc__)
    parser.add_argument(
        "--version", action="version", version=f"readablestem pipeline {PIPELINE_VERSION}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    evaluate = sub.add_parser(
        "eval", help="reports made from a replay of the test corpus"
    ).add_subparsers(dest="eval_command", required=True)
    eval_cli.register(evaluate)
    demo.register(sub)

    convert.register(sub)
    serve.register(sub)
    export_cli.register(sub)
    ops.register(sub)
    proof_cli.register(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        from readablestem.config import ConfigError  # not loaded by every command

        if not isinstance(exc, ConfigError):
            raise
        return _error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())

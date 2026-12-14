"""`gold layout ...`: reading-order gold built from sources (`readablestem.gold.layout_gold`).

A set is a folder outside the repository (`files/<id>.pdf`, `gold/<id>.json`); the repository
keeps a registry of its hashes under `data/gold/layout/`. `verify` checks a folder against
its registry. The commands that drew, registered and sampled a set were removed (in git at
079619a8).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from readablestem.cli.args import error as _error
from readablestem.core.paths import cache_dir
from readablestem.gold import layout_gold

REGISTRIES = Path("data/gold/layout")


def set_root(name: str, root: Path | None = None) -> Path:
    """Where a set lies: `--root`, else `<cache home>/readablestem/layout-gold/<set>`."""
    return root or cache_dir("layout-gold", name)


def registry_path(name: str, path: Path | None = None) -> Path:
    from readablestem.cli.main import project_root

    return path or project_root() / REGISTRIES / f"{name}.json"


def held_out(registry: dict[str, Any], root: Path | None = None) -> bool:
    """Whether a set's documents and pages are not to be named, and its score is for a release
    only. A set is held out unless its registry says development (any other word, or none,
    fails closed). With `root`, a development registry speaks only for the folder it registers:
    a held-out folder under a development set's name, or given its registry, stays held out."""
    if registry.get("side") != "development":
        return True
    return root is not None and bool(layout_gold.verify_set(root, registry))


def _cmd_verify(args: argparse.Namespace) -> int:
    registry = registry_path(args.set, args.registry)
    root = set_root(args.set, args.root)
    if not registry.is_file():
        return _error(f"no registry at {registry}")
    if not (root / "gold").is_dir():
        return _error(f"no set at {root} (a folder with files/ and gold/)")
    listed = json.loads(registry.read_text(encoding="utf-8"))
    problems = layout_gold.verify_set(root, listed)
    for problem in problems:
        print(f"- {problem}", file=sys.stderr)
    if problems:
        return 1
    pages = sum(row["pages"] for row in listed["documents"])
    print(f"{args.set}: {len(listed['documents'])} documents, {pages} pages, as registered")
    return 0


def register(gold: argparse._SubParsersAction) -> None:
    parser = gold.add_parser(
        "layout", help="reading-order gold built from sources: verify"
    ).add_subparsers(dest="layout_command", required=True)

    def add_set(p: argparse.ArgumentParser) -> None:
        p.add_argument("--set", required=True, help="the set's name, e.g. layout-dev-1")
        p.add_argument("--root", type=Path, help="the set's folder (default: the cache)")

    verify = parser.add_parser("verify", help="check a set's folder against its registry")
    add_set(verify)
    verify.add_argument("--registry", type=Path, help="default: data/gold/layout/<set>.json")
    verify.set_defaults(func=_cmd_verify)

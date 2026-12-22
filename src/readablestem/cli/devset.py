"""CLI side of the extended development set: `gold devset ...` and `--set dev-v2` on `eval`.

The set itself (classes, parts, seal) is `readablestem.gold.devset`. `verify` checks it; the
`select` and `build` commands that made it are in git at bfe933e8. `eval pipeline --set dev-v2`
runs a task on it; `--part check` runs the sealed part, which keeps its extracted
files, caches and reports outside the repository and reports totals only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from readablestem.cli import heldout as heldout_cli
from readablestem.core.paths import cache_dir
from readablestem.gold import devset as ds


def data_root(path: Path | None = None) -> Path:
    from readablestem.cli.main import project_root

    return path or project_root() / ds.DATA_DIR


def cache_home() -> Path:
    """Where the sealed part is extracted and its runs are cached: outside the repository,
    next to the held-out folder (`$XDG_CACHE_HOME/readablestem/dev-v2`)."""
    return cache_dir("dev-v2")


# ------------------------------------------------------------------ eval --set dev-v2


def resolve_eval(
    part: str,
    root: Path | None,
    gold: Path | None,
    cache: Path | None,
    writes: tuple[tuple[str, Path | None], ...] = (),
) -> tuple[Path, Path | None, Path | None, dict] | str:
    """(gold dir, render cache, archive cache, report extras) for a `--set dev-v2` command,
    or an error message.

    `dev` is the committed gold (its files are checked against the manifest first). `check`
    is extracted from the sealed archive after its hash is checked; nothing it makes may
    lie inside the repository.
    """
    base = data_root(root)
    if gold is not None:
        return "--gold does not apply to --set dev-v2 (the set knows its own folders)"
    problems = ds.dev_problems(base) if part == "dev" else ds.seal_problems(base)
    if problems:
        lines = "".join(f"\n  - {p}" for p in problems)
        return f"the {part} part of the extended development set is not intact:{lines}"
    if part == "dev":
        return base / "dev", cache, None, {"set": ds.DEVSET, "part": "dev"}
    home = cache_home()
    cache_dir = cache or home / "eval-cache"
    for what, path in (("--cache", cache_dir), *writes):
        if path is None:
            continue
        message = heldout_cli.outside_project(path, what)
        if message:
            return message.replace("held-out", "sealed check")
    try:
        gold_dir = ds.load_check_part(base, home)
    except ds.DevsetError as exc:
        return str(exc)
    seal = json.loads((base / ds.SEAL_FILE).read_text(encoding="utf-8"))
    extra = {"set": ds.DEVSET, "part": "check", "seal_archive_sha256": seal["archive_sha256"]}
    return gold_dir, cache_dir, home / "openstax", extra


def report_path(part: str, task: str, out: Path | None) -> Path:
    if out is not None:
        return out
    from readablestem.cli.main import project_root

    if part == "check":
        return cache_home() / "reports" / f"check-{task}.json"
    return project_root() / ".local" / "eval" / "dev-v2" / f"dev-{task}.json"


# ----------------------------------------------------------------------- gold devset


def _cmd_verify(args: argparse.Namespace) -> int:
    base = data_root(args.root)
    problems = ds.verify(base)
    if problems:
        for problem in problems:
            print(f"- {problem}", file=sys.stderr)
        return 1
    seal = json.loads((base / ds.SEAL_FILE).read_text(encoding="utf-8"))
    print(
        f"{base.name}: dev part matches its manifest; check part is the sealed archive "
        f"(sha256 {seal['archive_sha256']})"
    )
    return 0


def register(gold: argparse._SubParsersAction) -> None:
    parser = gold.add_parser(
        "devset",
        help="the extended development set (dev-v2): verify",
    ).add_subparsers(dest="devset_command", required=True)

    verify = parser.add_parser(
        "verify", help="dev files against the manifest, check archive against the seal"
    )
    verify.add_argument("--root", type=Path, help="set folder (default: <project>/data/dev-v2)")
    verify.set_defaults(func=_cmd_verify)

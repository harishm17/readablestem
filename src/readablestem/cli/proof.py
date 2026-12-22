"""CLI: `readablestem proof --check`, the pins and the hashes of the recorded proof run.

    readablestem proof --check              the repository's default proof set
    readablestem proof --check --set ID     another proof set of proof/sets/
    readablestem proof --check --bundle DIR another copy of the recorded run

Nothing is run. Replaying the recorded run into PROOF.md needs the pipeline that recorded it:
check out the tag that docs/proof.md names and run `make proof` there.

Exit codes: 0 every pin that could be checked matches; 2 bad usage or setup; 3 a pin or a
bundle file does not match.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from readablestem.cli.args import error as _error
from readablestem.proof.errors import ProofError


def _cmd_proof(args: argparse.Namespace) -> int:
    from readablestem.cli.main import project_root
    from readablestem.proof.check import check_proof

    try:
        checks = check_proof(project_root(), args.set, args.bundle)
    except ProofError as exc:
        return _error(str(exc), exc.code)
    for check in checks:
        print(f"{check.status:<8} {check.name}: {check.detail}")
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    proof = sub.add_parser(
        "proof",
        help="check the pins and the hashes of the recorded proof run",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    proof.add_argument("--check", action="store_true", required=True, help="the only mode here")
    proof.add_argument("--set", help="proof set id (default: the repository's default)")
    proof.add_argument("--bundle", type=Path, help="recorded run to check (default: the set's)")
    proof.set_defaults(func=_cmd_proof)

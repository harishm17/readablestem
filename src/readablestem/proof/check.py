"""`proof --check`: the pins and the hashes of a recorded run. Nothing is run or replayed."""

from __future__ import annotations

from pathlib import Path

from readablestem.proof import registry
from readablestem.proof.bundle import Bundle
from readablestem.proof.errors import BundleError
from readablestem.proof.registry import PinCheck


def check_proof(
    root: Path, set_id: str | None = None, bundle_dir: Path | None = None
) -> list[PinCheck]:
    """What was checked, with its outcome. Raises on a mismatch."""
    pset = registry.resolve_set(root, set_id)
    checks: list[PinCheck] = []
    prereg = registry.check_prereg(pset, root)
    if prereg is not None:
        checks.append(prereg)
    try:
        bundle = Bundle.open(bundle_dir or root / pset.bundle)
    except BundleError as exc:
        checks.append(PinCheck("recorded run", "absent", str(exc)))
        bundle = None
    if bundle is not None:
        problems = bundle.verify()
        checks.append(
            PinCheck("recorded run", "mismatch", "; ".join(problems[:3]))
            if problems
            else PinCheck("recorded run", "ok", f"{len(bundle.files)} files match the manifest")
        )
        if bundle.set_id != pset.id:
            checks.append(PinCheck("recorded run", "mismatch", f"made for {bundle.set_id!r}"))
    gold = (root / pset.gold_dir) if pset.gold_dir else (bundle.gold_dir if bundle else None)
    if gold is not None and (gold / "manifest.json").is_file():
        checks.extend(registry.check_gold(gold, pset))
    else:
        checks.append(PinCheck("gold manifest", "absent", "no committed copy of the answer key"))
    registry.require_ok(checks)
    return checks

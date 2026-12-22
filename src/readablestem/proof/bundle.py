"""The bundle: a recorded run of the public proof, and the check that nobody changed it.

The run was recorded, and is replayed, by the code at the tag `proof-heldout-2026-10`
(docs/proof.md). Here a bundle is only checked: `bundle.json` lists every other file of the
folder with its SHA-256.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from readablestem.proof.errors import BundleError
from readablestem.proof.registry import sha256_file

BUNDLE_SCHEMA = 1
MANIFEST_NAME = "bundle.json"


def dump_line(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Bundle:
    """A recorded run on disk. Opening one reads `bundle.json` only; call `verify`."""

    def __init__(self, root: Path, manifest: dict[str, Any]) -> None:
        self.root = root
        self.manifest = manifest

    @classmethod
    def open(cls, root: Path) -> Bundle:
        path = root / MANIFEST_NAME
        if not path.is_file():
            raise BundleError(f"no recorded run at {root.name}/ (no {MANIFEST_NAME})")
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BundleError(f"{root.name}/{MANIFEST_NAME} cannot be read: {exc}") from exc
        if not isinstance(manifest, dict) or manifest.get("schema_version") != BUNDLE_SCHEMA:
            raise BundleError(
                f"{root.name}/{MANIFEST_NAME}: schema_version must be {BUNDLE_SCHEMA}"
            )
        return cls(root, manifest)

    @property
    def set_id(self) -> str:
        return str(self.manifest.get("set_id", ""))

    @property
    def files(self) -> dict[str, str]:
        return dict(self.manifest.get("files", {}))

    @property
    def gold_dir(self) -> Path:
        return self.root / "gold"

    def verify(self) -> list[str]:
        """Problems found, empty when every listed file is present and unchanged and no
        other file sits in the bundle. Reads every file once."""
        problems = []
        listed = self.files
        for rel, sha in sorted(listed.items()):
            path = self.root / rel
            if not path.is_file():
                problems.append(f"missing: {rel}")
            elif sha256_file(path) != sha:
                problems.append(f"changed: {rel}")
        on_disk = {
            p.relative_to(self.root).as_posix()
            for p in self.root.rglob("*")
            if p.is_file() and p.name != MANIFEST_NAME
        }
        problems.extend(f"not listed: {rel}" for rel in sorted(on_disk - set(listed)))
        return problems

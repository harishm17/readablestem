"""The corpus files one shard of CI's eval gate replays: `--only` arguments for `eval burden`.

Usage: uv run python scripts/eval_gate_shard.py INDEX/TOTAL

Every file of the manifest goes to exactly one of TOTAL shards, longest first to the lightest,
weighed by the pages its uploads had in the committed record (data/eval/burden-corpus.json); a
file the record does not hold weighs one page. The split depends only on the manifest and the
record, so every shard computes the same one. `eval burden --same` compares only the uploads
it measured, so the shards together hold the bar the whole replay holds.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

from readablestem.eval import measure

RECORD = Path(__file__).resolve().parents[1] / "data" / "eval" / "burden-corpus.json"


def split(total: int) -> list[list[str]]:
    """The corpus files of each of `total` shards."""
    pages = {
        row["upload"]: row["pages"]
        for row in json.loads(RECORD.read_text(encoding="utf-8"))["metrics"]["documents"]
    }
    weight: dict[str, float] = defaultdict(float)
    for upload in measure.every_upload():
        weight[upload.entry] += pages.get(upload.name, 1)
    shards: list[list[str]] = [[] for _ in range(total)]
    load = [0.0] * total
    for entry in sorted(weight, key=lambda e: (-weight[e], e)):
        lightest = min(range(total), key=lambda i: (load[i], i))
        load[lightest] += weight[entry]
        shards[lightest].append(entry)
    return shards


def main(argv: list[str]) -> int:
    try:
        index, total = (int(part) for part in argv[0].split("/"))
    except (IndexError, ValueError):
        print("usage: eval_gate_shard.py INDEX/TOTAL", file=sys.stderr)
        return 2
    if not 1 <= index <= total:
        print(f"shard {argv[0]}: INDEX must be within 1..TOTAL", file=sys.stderr)
        return 2
    for entry in split(total)[index - 1]:
        print(f"--only={entry}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

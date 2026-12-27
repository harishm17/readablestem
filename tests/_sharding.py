"""Split the test run into shards for CI, balanced by recorded durations.

`pytest --shard 2/4` runs the second of four shards. Tests are grouped by file (module-scoped
fixtures, such as the browser tests' servers, stay together) and the groups are dealt out
longest first to the lightest shard. A test file may group its tests itself with
`pytest.mark.xdist_group` (the hostile-input workflow does, by case); the group then is the
unit, so one file's groups can spread. A test with no such mark gets its file as its
`xdist_group` (tests/conftest.py), so `--dist loadgroup` keeps the same units on one worker
that the shards keep together. The result depends only on the collected tests and
`tests/shard_durations.json`, so every shard computes the same split. A test or file missing
from the durations file gets a default weight and still lands in exactly one shard.

CI proves that nothing is lost: each shard writes a report (`--shard-report`) and
`scripts/check_shards.py` checks that the shards' collections agree and that every collected
test ran in exactly one shard.

`--shard-record FILE` writes fresh durations after a run (see docs/development.md).
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

DURATIONS = Path(__file__).with_name("shard_durations.json")
# Seconds assumed for a test with no recorded duration. Recorded files list only tests above
# MIN_RECORDED, so most tests are "unknown" by design and cost this much each.
DEFAULT_SECONDS = 0.02
MIN_RECORDED = 0.05


def unit(item) -> str:
    """What a test is dealt out with: the name of its `xdist_group` mark, else its file."""
    mark = item.get_closest_marker("xdist_group")
    if mark is not None:
        return str(mark.args[0] if mark.args else mark.kwargs.get("name", "default"))
    return item.nodeid.split("::", 1)[0]


def parse_shard(value: str) -> tuple[int, int]:
    """`"2/4"` -> (2, 4). Shards count from 1."""
    try:
        index, total = (int(part) for part in value.split("/"))
    except ValueError:
        raise ValueError(f"--shard wants INDEX/TOTAL, for example 2/4 (got {value!r})") from None
    if not 1 <= index <= total:
        raise ValueError(f"--shard index must be within 1..TOTAL (got {value!r})")
    return index, total


def load_durations(path: Path = DURATIONS) -> dict[str, float]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def assign(tests: list[tuple[str, str]], total: int, durations: dict[str, float]) -> dict[str, int]:
    """Shard number (1..total) for every unit of `tests`, (unit, test id) pairs."""
    weight: dict[str, float] = defaultdict(float)
    for group, nodeid in tests:
        weight[group] += durations.get(nodeid, DEFAULT_SECONDS)
    load = [0.0] * total
    shard_of: dict[str, int] = {}
    for group in sorted(weight, key=lambda g: (-weight[g], g)):
        lightest = min(range(total), key=lambda i: (load[i], i))
        load[lightest] += weight[group]
        shard_of[group] = lightest + 1
    return shard_of


def select(items: list, index: int, total: int, durations: dict[str, float]):
    """Split `items` into (kept, dropped) for shard `index` of `total`."""
    units = [unit(item) for item in items]
    tests = [(group, item.nodeid) for group, item in zip(units, items, strict=True)]
    shard_of = assign(tests, total, durations)
    kept, dropped = [], []
    for item, group in zip(items, units, strict=True):
        (kept if shard_of[group] == index else dropped).append(item)
    return kept, dropped

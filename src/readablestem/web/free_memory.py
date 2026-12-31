"""How much memory this service may still take, asked before a document starts beside one
that is converting (`worker.Worker.claim`). The first never asks: it starts as it always has.

Two conversions share one machine with the uploads of everybody else. What they will need cannot
be seen when the second starts (the first may be on its first page), so the question is whether
all of it would still fit: `ROOM_BESIDE_BYTES`.

And how many processors it has (`processors`), which decides what may convert beside a long LaTeX
file (`fair_queue`)."""

from __future__ import annotations

import functools
import os
from pathlib import Path

from readablestem.core import sandbox

# Two documents at their peak took 3.6 GB in all: 100 photographed pages, and 20 beside them, with
# their finished pages made at the same moment (docs/deploy-railway.md, "Sizing"). About 0.25 GB of
# that is the web process at rest, in use already, and 0.9 GB two uploads of 81 MB. Every place for
# uploads taken by the largest and heaviest files measured is 2.4 GB: 900 MB in the web process
# and three checks of 483 MB. In all 4.9 GB.
ROOM_BESIDE_BYTES = 5_000_000_000
# More for each document beyond the second. Those are short (`fair_queue.beside`): a typed one of
# 10 pages took 485 MB, a file of 83 MB with 6 photographed pages 670 MB (four of them 3.0 GB with
# the web process, two 1.7). Ordinary photographed ones add nothing: 100 pages with 6, 5 and 5
# beside them took 2.0 GB where 100 with 20 took 2.2.
ROOM_FURTHER_BYTES = 500_000_000


def free_bytes(group: Path | None = None, machine: Path = Path("/proc/meminfo")) -> int | None:
    """What is left under the limit of this process's container (cgroup v2) and of every group
    around it, and of the machine: the least of them. Cached files and file names do not count as
    used: the kernel drops them when memory is asked for. None when a number cannot be read."""
    group = group or sandbox.cgroup_parent() or Path("/sys/fs/cgroup")
    try:
        available = _numbers(machine)["MemAvailable:"] * 1024
        for folder in (group, *group.parents):
            limit = folder / "memory.max"
            if not limit.exists() or (most := limit.read_text().strip()) == "max":
                continue
            held = _numbers(folder / "memory.stat")
            cached = held["active_file"] + held["inactive_file"] + held["slab_reclaimable"]
            used = int((folder / "memory.current").read_text()) - cached
            available = min(available, int(most) - used)
    except (OSError, ValueError, KeyError):
        return None
    return available


@functools.cache
def processors(group: Path | None = None) -> float:
    """How many processors this process may keep busy: those it may run on, or less when its
    container (cgroup v2) or a group around it has a smaller share. 1 when that cannot be read."""
    group = group or sandbox.cgroup_parent() or Path("/sys/fs/cgroup")
    try:
        least = float(len(os.sched_getaffinity(0)))
        for folder in (group, *group.parents):
            limit = folder / "cpu.max"
            if not limit.exists():
                continue
            share, period = limit.read_text().split()
            if share != "max":
                least = min(least, int(share) / int(period))
    except (AttributeError, OSError, ValueError):  # AttributeError: not Linux
        return 1.0
    return least


def _numbers(file: Path) -> dict[str, int]:
    """The lines "name number ..." of a kernel file."""
    lines = (line.split() for line in file.read_text().splitlines())
    return {words[0]: int(words[1]) for words in lines if len(words) > 1}

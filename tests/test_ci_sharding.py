"""A test file with no recorded time still lands in exactly one CI shard."""

from __future__ import annotations

import _sharding


def test_an_unrecorded_test_lands_in_exactly_one_shard():
    nodeids = [f"tests/test_new_{i}.py::test_x" for i in range(7)]
    placed = _sharding.assign(nodeids, 3, {})
    assert sorted(placed) == sorted({n.split("::")[0] for n in nodeids})
    assert set(placed.values()) <= {1, 2, 3}

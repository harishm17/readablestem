"""The CI test shards (tests/_sharding.py, scripts/check_shards.py) lose and repeat nothing,
and together request every route of the app (tests/_routes.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_shards", ROOT / "scripts" / "check_shards.py")
assert spec and spec.loader
check_shards = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_shards)
gate_spec = importlib.util.spec_from_file_location(
    "eval_gate_shard", ROOT / "scripts" / "eval_gate_shard.py"
)
assert gate_spec and gate_spec.loader
eval_gate_shard = importlib.util.module_from_spec(gate_spec)
gate_spec.loader.exec_module(eval_gate_shard)


def test_the_eval_gate_shards_replay_every_corpus_file_once():
    from readablestem.eval import measure

    shards = eval_gate_shard.split(2)
    dealt = [entry for shard in shards for entry in shard]
    assert sorted(dealt) == sorted({upload.entry for upload in measure.every_upload()})
    assert all(shards)


def report(shard, collected, ran):
    return {"shard": shard, "collected": collected, "ran": ran}


def test_check_shards_names_a_test_no_shard_ran():
    reports = [report("1/2", ["a", "b"], ["a"]), report("2/2", ["a", "b"], [])]
    assert any("ran in no shard: b" in p for p in check_shards.check(reports, 2))


def test_check_shards_names_a_route_no_shard_got_an_answer_from():
    def seen(shard, requested, answered, allowed=()):
        routes = {"known": ["GET /a", "GET /b", "POST /c", "POST /d"], "requested": requested}
        routes |= {"answered": answered, "allowed": list(allowed)}
        return report(shard, [], []) | {"routes": routes}

    count, problems = check_shards.routes(
        [seen("1/2", ["GET /a", "POST /d"], ["GET /a"]), seen("2/2", [], [], ["POST /c"])]
    )
    assert count == 4 and problems == [
        "no test requests the route: GET /b",
        "tests of this route only get refusals, never its own answer: POST /d",
    ]
    # A shard that measured nothing is not a pass.
    assert check_shards.routes([seen("1/2", [], []), report("2/2", [], [])])[1][0] == (
        "shard 2/2 wrote no list of routes"
    )

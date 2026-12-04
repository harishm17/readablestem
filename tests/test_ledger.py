"""`readablestem eval ledger`: what the quality ledger says of planted records, which lines it
holds against a bar, and what it refuses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from readablestem.cli.main import main
from readablestem.eval import ledger, order
from readablestem.ops import profile
from readablestem.pipeline.run import PIPELINE_VERSION


def _record(metrics: dict[str, Any], *, side: str = "held-out", **changed: Any) -> dict[str, Any]:
    """A kept record of this release under the production profile."""
    production = profile.load()
    stamps = {
        "set": "made",
        "split": {"name": side, "seed": "made", "set_sha256": "a" * 64, "documents": 3},
        "profile": {"name": production.name, "sha256": production.sha256, "confirmed": False},
        "pipeline_version": PIPELINE_VERSION,
        "commit": "none",
        "not_finished": [],
    }
    return stamps | changed | {"metrics": metrics}


def _whole(silent: tuple[int, ...], pages: int = 10) -> dict[str, Any]:
    """Whole documents with planted silent errors, one count a document."""
    return {"documents": [{"pages": pages, "silent_errors": errors} for errors in silent]}


def _ledger(folder: Path, record: dict[str, Any], *args: str) -> tuple[int, dict[str, Any]]:
    """Keep `record` as the whole-document record of `folder` and make the ledger."""
    (folder / "whole-made.json").write_text(json.dumps(record), encoding="utf-8")
    out = folder / "ledger.json"
    out.unlink(missing_ok=True)
    code = main(["eval", "ledger", "--records", str(folder), "--out", str(out), *args])
    return code, json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}


def _line(made: dict[str, Any], key: str) -> dict[str, Any]:
    (row,) = [row for row in made["rows"] if row["key"] == key]
    (line,) = row["measured"]
    return line


def test_planted_errors_and_flags_are_counted_and_rule_decisions_stand_apart(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metrics = _whole((1, 1, 0))
    one, two = metrics["documents"][:2]
    one |= {"doubt_false": 3, "doubt_true": 1, "rule_required": {"exam_structure": 2}}
    two |= {"doubt_false": 1, "doubt_true": 1, "rule_required": {"stereo": 1}}
    metrics["rule_owners"] = {"stereo": "the structure reader"}

    code, made = _ledger(tmp_path, _record(metrics))
    printed = capsys.readouterr().out

    assert code == 0
    silent = _line(made, "whole.silent_errors")
    assert (silent["k"], silent["n"], silent["label"]) == (2, 30, ledger.HELD_OUT)
    assert "6.7 per 100" in printed and "2 in 30 pages" in printed
    assert "1 of 3 documents" in printed
    flags = _line(made, "whole.false_flags")
    assert flags["value"] == 2.0 and flags["counts"] == "4 false, 2 true"
    assert [(rule["rule"], rule["decisions"]) for rule in made["rules"]] == [
        ("exam_structure", 2),
        ("stereo", 1),
    ]
    assert "the structure reader" in printed and "not named" in printed


@pytest.mark.parametrize(
    ("pages", "side", "goal"),
    [(237, "held-out", "not shown"), (400, "held-out", "met"), (400, "development", "")],
)
def test_a_goal_is_met_only_by_a_held_out_figure_whose_bound_is_inside_it(
    tmp_path: Path, pages: int, side: str, goal: str
) -> None:
    code, made = _ledger(tmp_path, _record(_whole((0,), pages), side=side))
    silent = _line(made, "whole.silent_errors")
    assert code == 0 and silent["value"] == 0
    assert silent["goal_bar"] == goal
    if pages == 237:  # nothing found in 237 pages still allows about 1.3 in 100
        assert 1.2 < silent["bound"] < 1.3


def test_a_held_out_figure_worse_than_its_release_bar_fails_the_release(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, _ = _ledger(tmp_path, _record(_whole((1, 1, 0))), "--register-bars")
    bars = json.loads((tmp_path / ledger.BARS_FILE).read_text(encoding="utf-8"))["bars"]
    assert first == 0 and bars["whole.silent_errors"]["value"] == pytest.approx(100 * 2 / 30)

    same, made = _ledger(tmp_path, _record(_whole((2, 0, 0))))
    assert same == 0 and _line(made, "whole.silent_errors")["release_bar"] == "met"
    capsys.readouterr()

    worse, _ = _ledger(tmp_path, _record(_whole((2, 1, 0))))
    assert worse == 1 and "The release FAILS" in capsys.readouterr().out

    # A development score is held against no bar, so it cannot stand in for the held-out one.
    development = _record(_whole((2, 1, 0)), side="development")
    assert _ledger(tmp_path, development)[0] == 0
    assert _ledger(tmp_path, development, "--for-release")[0] == 1
    earlier = _record(_whole((0, 0, 0)), pipeline_version="0.0.1")
    code, made = _ledger(tmp_path, earlier, "--for-release")
    assert code == 1 and _line(made, "whole.silent_errors")["label"] == ledger.EARLIER

    # A record that set uploads apart (their answers owed) measured part of its set: the
    # ledger says so, and its figure is no new bar.
    (tmp_path / ledger.BARS_FILE).unlink()
    part = _record(_whole((0, 0, 0)) | {"uploads": {"answers_missing": {"a": 4, "b": 2}}})
    code, made = _ledger(tmp_path, part, "--register-bars")
    assert _line(made, "whole.silent_errors")["set_apart"] == 2
    assert "2 uploads set apart" in capsys.readouterr().out
    written = tmp_path / ledger.BARS_FILE
    assert (
        not written.is_file()
        or "whole.silent_errors" not in json.loads(written.read_text())["bars"]
    )
    # Nor is it held against a bar: a figure of part of the set cannot pass a release.
    _ledger(tmp_path, _record(_whole((1, 1, 0))), "--register-bars")
    code, made = _ledger(tmp_path, part, "--for-release")
    assert code == 1
    assert _line(made, "whole.silent_errors")["release_bar"].startswith("not judged")


def test_a_record_without_the_production_profile_hash_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, made = _ledger(tmp_path, _record(_whole((0, 0, 0)), profile={}))
    assert code == 2 and not made
    assert "whole-made.json does not say the profile hash" in capsys.readouterr().err


def test_the_kept_records_feed_every_row_that_names_their_eval(tmp_path: Path) -> None:
    out = tmp_path / "ledger.json"
    assert main(["eval", "ledger", "--out", str(out)]) == 0
    rows = json.loads(out.read_text(encoding="utf-8"))["rows"]
    kept = {row.key for row in ledger.ROWS if row.eval in ("order", "burden", "outputs")}
    assert kept and {row["key"] for row in rows if row["measured"]} >= kept


def _order_view(scorer: int, right: int) -> dict[str, Any]:
    all_ = {"pages": 100, "right": right, "documents": 10, "documents_right": 5}
    return {"scorer": scorer, "sources": {"html": {"all": all_ | {"pages_with": {"furniture": 4}}}}}


def test_an_order_bar_is_read_from_the_view_scored_by_the_version_it_was_registered_under(
    tmp_path: Path,
) -> None:
    # A record holds the current version's figures and, under `bar`, the same run by the one before.
    now = _order_view(order.VERSION, right=90) | {"bar": _order_view(order.BAR_VERSION, right=80)}
    record = _record(now)
    (tmp_path / "order-made.json").write_text(json.dumps(record), encoding="utf-8")
    bar = {
        "value": 20.0,
        "set": "made",
        "set_sha256": "a" * 64,
        "release": "x",
        "scorer": order.BAR_VERSION,
    }
    (tmp_path / ledger.BARS_FILE).write_text(
        json.dumps({"bars": {"pages.not_right": bar}}), encoding="utf-8"
    )
    out = tmp_path / "ledger.json"
    assert main(["eval", "ledger", "--records", str(tmp_path), "--out", str(out)]) == 0
    line = _line(json.loads(out.read_text(encoding="utf-8")), "pages.not_right")
    # 20 of 100 not right by version 6, not the 10 of version 7: equal to the bar, not better.
    assert (line["value"], line["scorer"], line["release_bar"]) == (20.0, order.BAR_VERSION, "met")

    # A record with no figures by the bar's version cannot be held to it.
    (tmp_path / "order-made.json").write_text(json.dumps(_record(_order_view(order.VERSION, 90))))
    assert main(["eval", "ledger", "--records", str(tmp_path), "--out", str(out)]) == 2


def _order_record(set_name: str, digit: str, *, v7: int, v6: int, **changed: Any) -> dict[str, Any]:
    """A kept order record of a held-out set: this scorer's figures, the earlier one's in `bar`."""
    split = {"name": "held-out", "seed": set_name, "set_sha256": digit * 64, "documents": 10}
    now = _order_view(order.VERSION, right=v7) | {"bar": _order_view(order.BAR_VERSION, right=v6)}
    return _record(now, set=set_name, split=split, **changed)


def _keep(folder: Path, set_name: str, record: dict[str, Any]) -> None:
    (folder / f"order-{set_name}.json").write_text(json.dumps(record), encoding="utf-8")


def _bars(folder: Path) -> dict[str, Any]:
    return json.loads((folder / ledger.BARS_FILE).read_text(encoding="utf-8"))["bars"]


def _run(folder: Path, *args: str) -> tuple[int, dict[str, Any]]:
    out = folder / "ledger.json"
    out.unlink(missing_ok=True)
    code = main(["eval", "ledger", "--records", str(folder), "--out", str(out), *args])
    return code, json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}


def test_a_bar_is_replaced_under_the_current_scorer_and_held_to_its_figures(
    tmp_path: Path,
) -> None:
    _keep(tmp_path, "one", _order_record("one", "a", v7=90, v6=80))
    old = {
        "value": 20.0,
        "set": "one",
        "set_sha256": "a" * 64,
        "release": "x",
        "scorer": order.BAR_VERSION,
    }
    (tmp_path / ledger.BARS_FILE).write_text(
        json.dumps({"bars": {"pages.not_right": old}}), encoding="utf-8"
    )
    assert _run(tmp_path)[0] == 0  # held to version 6 as before
    assert _run(tmp_path, "--replace-bar", "pages.not_right")[0] == 0
    bar = _bars(tmp_path)["pages.not_right"]  # one bar stays written as one bar
    assert (bar["scorer"], bar["value"], bar["set"]) == (order.VERSION, 10.0, "one")

    # Version 6 would still pass this run (20 of 100 against 20); version 7 does not.
    _keep(tmp_path, "one", _order_record("one", "a", v7=85, v6=80))
    code, made = _run(tmp_path)
    assert code == 1 and _line(made, "pages.not_right")["release_bar"] == "worse"


def test_a_row_holds_a_bar_for_each_set_and_each_is_judged_on_its_own_record(
    tmp_path: Path,
) -> None:
    _keep(tmp_path, "one", _order_record("one", "a", v7=90, v6=80))
    old = {
        "value": 20.0,
        "set": "one",
        "set_sha256": "a" * 64,
        "release": "x",
        "scorer": order.BAR_VERSION,
    }
    (tmp_path / ledger.BARS_FILE).write_text(
        json.dumps({"bars": {"pages.not_right": old}}), encoding="utf-8"
    )
    _keep(tmp_path, "two", _order_record("two", "b", v7=95, v6=90))
    # The bar of the first set stays as written; the second set's is registered under 7.
    assert _run(tmp_path, "--register-bars")[0] == 0
    first, second = _bars(tmp_path)["pages.not_right"]
    assert (first, second["scorer"], second["value"]) == (old, order.VERSION, 5.0)
    # Both sets' bars are held on the file's own format afterwards.
    assert ledger.read_bars(tmp_path / ledger.BARS_FILE)["pages.not_right"] == [first, second]

    code, made = _run(tmp_path, "--for-release")
    assert code == 0
    row = next(row for row in made["rows"] if row["key"] == "pages.not_right")
    assert {(line["set"], line["scorer"], line["release_bar"]) for line in row["measured"]} == {
        ("one", order.BAR_VERSION, "met"),
        ("two", order.VERSION, "met"),
    }
    _keep(tmp_path, "two", _order_record("two", "b", v7=94, v6=90))  # one more page not right
    assert _run(tmp_path)[0] == 1
    # A set that is not scored this release fails `--for-release` on that set alone.
    _keep(tmp_path, "two", _order_record("two", "b", v7=95, v6=90, pipeline_version="0.0.1"))
    assert _run(tmp_path)[0] == 0
    code, made = _run(tmp_path, "--for-release")
    assert code == 1


def test_a_record_of_part_of_a_set_registers_no_bar(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ledger.BARS_FILE).write_text(json.dumps({"bars": {}}), encoding="utf-8")
    steps = [{"upload": "a", "step": "page_type", "page": 6, "reason": "work_budget"}]
    uploads = {"uploads": {"measured": 17, "answers_missing": {"b": 42}}}
    for part in ({"not_finished": steps}, {}):
        record = _order_record("two", "b", v7=95, v6=90, **part)
        if not part:
            record["metrics"] |= uploads
        _keep(tmp_path, "two", record)
        assert _run(tmp_path, "--register-bars")[0] == 0
        assert not _bars(tmp_path)
        assert "part of the set was not measured" in capsys.readouterr().err
        # Named by `--replace-bar`, the request cannot be met and is refused.
        assert _run(tmp_path, "--replace-bar", "pages.not_right")[0] == 2
        assert "can be no release bar" in capsys.readouterr().err

    # A set kept twice: the whole record gives the bar, written once, and the partial one is
    # left out; two whole records of one set are refused by name.
    _keep(tmp_path, "two", _order_record("two", "b", v7=95, v6=90))
    part = _order_record("two", "b", v7=80, v6=70, not_finished=steps)
    (tmp_path / "order-two-part.json").write_text(json.dumps(part), encoding="utf-8")
    assert _run(tmp_path, "--replace-bar", "pages.not_right")[0] == 0
    written = capsys.readouterr().err.splitlines()[0].removeprefix("release bars written: ")
    assert written.split(", ").count("pages.not_right") == 1
    assert _bars(tmp_path)["pages.not_right"]["value"] == 5.0
    again = _order_record("two", "b", v7=96, v6=90)
    (tmp_path / "order-two-again.json").write_text(json.dumps(again), encoding="utf-8")
    assert _run(tmp_path, "--replace-bar", "pages.not_right")[0] == 2
    err = capsys.readouterr().err
    assert "order-two.json" in err and "order-two-again.json" in err
    assert _bars(tmp_path)["pages.not_right"]["value"] == 5.0

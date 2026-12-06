"""`readablestem eval burden`: the decisions a page asks of a reviewer, and the bar a
conversion that asks for more fails."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from readablestem.cli.main import main
from readablestem.eval.measure import Converted

PAGES = 10


def asked(page: int, kind: str, *reasons: str) -> dict:
    return {"page": page, "kind": kind, "reasons": list(reasons), "members": 1}


def measured(*more: dict, missed: int = 0) -> list[Converted]:
    """Two corpus files as a replay measured them: 10 ordinary pages that ask for two
    decisions (and `more`), and a 2-page scan that asks for one on each page."""
    lecture = [asked(0, "equation", "style_mismatch"), asked(3, "figure", "below_accept"), *more]
    scan = [asked(0, "figure", "page_kept_as_image"), asked(1, "figure", "page_kept_as_image")]
    return [
        Converted("w_lecture_5111", pages=PAGES, kinds=["typical"] * PAGES, decisions=lecture),
        Converted(
            "w_scan_slides+image_pages", pages=2, kinds=["scan"] * 2, decisions=scan, missed=missed
        ),
    ]


def records(tmp_path, name: str, run: list[Converted]):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps({"runs": [[done.as_dict() for done in run]]}))
    return path


def burden(*args) -> int:
    return main(["eval", "burden", *map(str, args)])


@pytest.mark.parametrize("command", ["cost", "speed", "burden", "outputs", "order"])
def test_a_replay_in_which_nothing_could_be_measured_says_so(command, tmp_path, capsys):
    failed = [Converted("w_lecture_5111", pages=PAGES, error="conversion failed")]
    kept = tmp_path / "kept.json"
    kept.write_text(json.dumps({"runs": [[done.as_dict() for done in failed]] * 2}))

    code = main(["eval", command, "--from", str(kept), "--out", str(tmp_path / "out.json")])

    assert code == 2
    assert "no upload could be measured" in capsys.readouterr().err


def test_a_conversion_that_asks_for_more_fails_the_bar(tmp_path, capsys):
    before, after = tmp_path / "before.json", tmp_path / "after.json"
    assert burden("--from", records(tmp_path, "a", measured()), "--out", before) == 0
    # One more question on a page that already had one, for a reason not seen before.
    more = records(tmp_path, "b", measured(asked(3, "table", "table.ragged_rows")))
    assert burden("--from", more, "--out", after, "--against", before) == 1
    said = capsys.readouterr().out

    was, now = (json.loads(path.read_text())["metrics"] for path in (before, after))
    assert (was["pages"], was["decisions"], now["decisions"]) == (12, 4, 5)
    assert (was["kinds"]["typical"]["per_page"], now["kinds"]["typical"]["per_page"]) == (0.2, 0.3)
    assert was["kinds"]["scan"]["per_page"] == now["kinds"]["scan"]["per_page"] == 1.0
    # Most ordinary pages ask nothing: the median page is 0 and the document is not.
    one_page = now["kinds"]["typical"]["page"]
    assert (one_page["p50"], one_page["max"]) == (0, 2)
    assert now["items"] == {"figure": 3, "equation": 1, "table": 1}
    assert now["reasons"]["table.ragged_rows"] == {"decisions": 1, "per_100_pages": 8.33}
    assert "typical: 0.300 decisions a page, 0.200 before" in said
    # The scan did not change, and the same record against itself meets the bar.
    assert "scan: 1.000" not in said
    assert burden("--from", more, "--against", after) == 0


def test_what_was_not_measured_whole_is_left_out_and_not_judged(tmp_path, capsys):
    before, after = tmp_path / "before.json", tmp_path / "after.json"
    assert burden("--from", records(tmp_path, "a", measured()), "--out", before) == 0

    # A request the recording could not answer fails its element, and a failed element is
    # a decision the recording made: the upload is named and its pages are not counted.
    short = records(tmp_path, "short", measured(missed=3))
    assert burden("--from", short, "--out", after, "--against", before) == 2
    now = json.loads(after.read_text())["metrics"]
    assert now["uploads"]["answers_missing"] == {"w_scan_slides+image_pages": 3}
    assert now["uploads"]["not_recorded"] == 3  # counted apart, never as a decision
    assert (now["uploads"]["measured"], now["pages"], now["decisions"]) == (1, PAGES, 2)
    # what was left out is printed with its count, for the person reading the replay
    assert "w_scan_slides+image_pages (3)" in capsys.readouterr().out

    # A record kept before decisions were measured says nothing about them: it is not a
    # document that asks for none.
    old = measured()
    old[0] = replace(old[0], decisions=None)
    assert burden("--from", records(tmp_path, "old", old), "--out", after) == 0
    now = json.loads(after.read_text())["metrics"]
    assert now["uploads"]["not_measured"] == ["w_lecture_5111"]
    assert (now["pages"], now["decisions"]) == (2, 2)


def test_a_record_kept_up_to_date_fails_a_change_in_either_direction(tmp_path, capsys):
    """CI's eval gate (`--same`): a rule that asks about less is as much a change as one that
    asks about more, and an upload this machine cannot replay is not compared."""
    record, after = tmp_path / "record.json", tmp_path / "after.json"
    more = measured(asked(3, "table", "table.ragged_rows"))
    assert burden("--from", records(tmp_path, "a", more), "--out", record) == 0

    fewer = records(tmp_path, "b", measured())
    assert burden("--from", fewer, "--out", after, "--against", record) == 0  # the old bar
    assert burden("--from", fewer, "--out", after, "--against", record, "--same") == 1
    assert "w_lecture_5111: 2 decisions on 10 pages, 3 on 10 in the record" in (
        capsys.readouterr().out
    )

    # The same documents on a machine that has the answers of the lecture only.
    assert burden("--from", records(tmp_path, "c", more[:1]), "--against", record, "--same") == 0

    # The answers the recording lacks are part of the record too (the workflow suite reads
    # which files owe answers from it): a record made while 3 were missing is stale once the
    # recording holds them.
    owing = tmp_path / "owing.json"
    assert burden("--from", records(tmp_path, "d", measured(missed=3)), "--out", owing) == 0
    assert (
        burden("--from", records(tmp_path, "e", measured(missed=3)), "--against", owing, "--same")
        == 0
    )
    assert burden("--from", records(tmp_path, "f", measured()), "--against", owing, "--same") == 1
    assert "3 in the record" in capsys.readouterr().out


def test_a_decision_of_a_high_band_that_became_optional_fails_the_bar(tmp_path, capsys):
    """A rule that moves a risky decision to a note lowers the count and passes it; the bar
    names the element. A record made before bands were kept is compared by the counts and says
    the band check was not made."""

    def lecture(*, asks: list[tuple[str, int]], optional: list[str]) -> list[Converted]:
        decisions = [asked(0, "equation") | {"element": e, "band": b} for e, b in asks]
        return [
            Converted(
                "w_lecture_5111",
                pages=PAGES,
                kinds=["typical"] * PAGES,
                decisions=decisions,
                optional=optional,
            )
        ]

    before = tmp_path / "before.json"
    two = lecture(asks=[("p1-e2", 2), ("p3-e1", 4)], optional=[])
    assert burden("--from", records(tmp_path, "a", two), "--out", before) == 0
    # Band 4 becomes optional: the count falls, and that is allowed.
    low = lecture(asks=[("p1-e2", 2)], optional=["p3-e1"])
    assert burden("--from", records(tmp_path, "b", low), "--against", before) == 0
    capsys.readouterr()
    # Band 2 becomes optional: named.
    high = lecture(asks=[("p3-e1", 4)], optional=["p1-e2"])
    assert burden("--from", records(tmp_path, "c", high), "--against", before) == 1
    assert "w_lecture_5111 p1-e2: a decision of band 2 before, optional now" in (
        capsys.readouterr().out
    )
    # An earlier record without bands: the counts only, and the output says so.
    plain = tmp_path / "plain.json"
    assert burden("--from", records(tmp_path, "d", measured()), "--out", plain) == 0
    assert burden("--from", records(tmp_path, "e", measured()), "--against", plain) == 0
    assert "band check was not made" in capsys.readouterr().out


def test_a_formula_accepted_with_nothing_to_hold_it_against_is_counted_by_cause(tmp_path):
    run = measured()
    run[0] = replace(
        run[0],
        not_compared={
            "equations": 7,
            "tables_with_math": 2,
            "causes": {"equation.not_compared:no_characters": 2, "table.math_not_compared:x": 1},
        },
    )
    run[1] = replace(
        run[1], not_compared={"equations": 1, "causes": {"equation.not_compared:no_characters": 1}}
    )
    out = tmp_path / "out.json"
    assert burden("--from", records(tmp_path, "a", run), "--out", out) == 0
    held = json.loads(out.read_text())["metrics"]["not_compared"]
    assert (held["equations"], held["tables_with_math"]) == (8, 2)
    assert held["causes"] == {
        "equation.not_compared:no_characters": 3,
        "table.math_not_compared:x": 1,
    }

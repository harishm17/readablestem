"""`readablestem eval burden`: the decisions a page asks of a reviewer, and the bar a
conversion that asks for more fails."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from readablestem.cli.main import main
from readablestem.core.types import DocumentResult
from readablestem.eval import content, measure
from readablestem.eval.measure import Converted
from readablestem.pipeline import tables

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


def records(tmp_path, name: str, run: list[Converted], source: list | None = None):
    """Kept records as `--records` writes them; `source` is the state of the source they were
    measured on (a file kept before it was written has none)."""
    path = tmp_path / f"{name}.json"
    kept = {"runs": [[done.as_dict() for done in run]]}
    path.write_text(json.dumps(kept | ({"source": source} if source else {})))
    return path


def burden(*args) -> int:
    return main(["eval", "burden", *map(str, args)])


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
    # A replay that could not run an upload the record measured (its file not fetched here)
    # does not write over the record: it would measure fewer uploads and say nothing.
    kept = after.read_text()
    unfetched = [measured()[0], Converted("w_scan_slides+image_pages", error="not_fetched")]
    assert burden("--from", records(tmp_path, "c", unfetched), "--out", after) == 2
    assert after.read_text() == kept and "w_scan_slides+image_pages" in capsys.readouterr().err


def test_a_report_made_from_kept_records_is_stamped_with_the_state_they_were_measured_on(
    tmp_path,
):
    """`--from` measures nothing, so the commit of the day is not the code that made the
    decisions: the report takes the state the records carry, and records that carry none
    are stamped as made on a tree with changes."""
    sha = "ab" * 20
    kept, bare = tmp_path / "kept.json", tmp_path / "bare.json"
    assert burden("--from", records(tmp_path, "k", measured(), [sha, False]), "--out", kept) == 0
    stamped = json.loads(kept.read_text())
    assert (stamped["provenance"]["commit"], stamped["provenance"]["clean"]) == (sha, True)
    assert stamped["commit"] == sha
    assert burden("--from", records(tmp_path, "n", measured()), "--out", bare) == 0
    unstamped = json.loads(bare.read_text())
    assert unstamped["provenance"]["clean"] is False and unstamped["commit"].endswith("+changes")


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


def test_a_page_that_says_something_else_fails_until_the_record_is_made_again(tmp_path, capsys):
    """A lost heading or a changed sign asks no more decisions, so the counts pass it. The words
    of a file that may be in the repository are shown; of any other only that a page changed."""

    def pages(*lines: str, in_clear: bool) -> list[dict]:
        html = "".join(f"<p>{line}</p>" for line in lines)
        result = DocumentResult.model_construct(html=f"<main>{html}</main>", fixes=[])
        return content.pages_of(result, in_clear=in_clear)

    def run(sign: str) -> list[Converted]:
        lecture, scan = measured()
        mark = {"minus": "\u2212", "plus": "+"}[sign]  # in the page's own MathML
        formula = f"<math><mi>a</mi><mo>{mark}</mo><mi>b</mi></math>"
        open_file = pages("Energy", formula, in_clear=True)
        kept_out = pages(f"private {sign} words", in_clear=False)
        return [replace(lecture, content=open_file), replace(scan, content=kept_out)]

    record, old = tmp_path / "record.json", tmp_path / "old.json"
    assert burden("--from", records(tmp_path, "a", run("minus")), "--out", record) == 0
    assert "private" not in record.read_text()
    same = records(tmp_path, "b", run("minus"))
    assert burden("--from", same, "--against", record, "--same") == 0
    capsys.readouterr()

    changed = records(tmp_path, "c", run("plus"))
    assert burden("--from", changed, "--against", record, "--same") == 1
    said = capsys.readouterr().out
    assert "a minus b" in said and "a plus b" in said and "Energy" not in said
    assert "w_scan_slides+image_pages" in said and "private" not in said

    # A file that converted for the record and fails now is a difference; one that this machine
    # does not have is not.
    lecture, scan = run("minus")
    for error, met in (("internal_error", 1), ("not_fetched", 0)):
        broken = [lecture, Converted(scan.upload, error=error)]
        stopped = records(tmp_path, error, broken)
        assert burden("--from", stopped, "--against", record, "--same") == met
    assert "w_scan_slides+image_pages: its conversion failed now" in capsys.readouterr().out

    # A record that holds no words cannot vouch for them.
    was = json.loads(record.read_text())
    del was["metrics"]["content"]
    old.write_text(json.dumps(was))
    assert burden("--from", same, "--against", old, "--same") == 1


def test_a_replay_refuses_to_start_on_a_machine_without_the_table_detector(monkeypatch):
    # Its table searches would not be made, and no fact says so: its pages would lack tables.
    monkeypatch.setattr(tables, "load_detector", lambda: False)
    with pytest.raises(measure.NoTableDetector):
        measure.run([measure.Upload("w_lecture_5111")])

"""Gold cut to pages of the committed demo PDF (OpenStax Physics 2.3, CC BY 4.0), the plumbing
input, and the command line."""

from __future__ import annotations

import pytest

from parsers_bench import cli, devgold


@pytest.fixture(scope="module")
def records() -> list[dict]:
    return devgold.section_records(cli.GOLD_DIR, cli.DEV_BOOK, cli.DEV_PAGE)


@pytest.fixture(scope="module")
def pdf() -> bytes:
    return cli.DEMO_PDF.read_bytes()


def test_default_pages_hold_one_inline_and_one_block_equation_and_some_headings(
    records: list[dict], pdf: bytes
) -> None:
    subset = devgold.restrict(records, pdf, [9, 10], section="s")
    assert [e["display"] for e in subset.equations] == ["inline", "block"]
    assert len(subset.headings) == 6
    assert subset.figures_on_pages == 1
    assert subset.unplaced_equations == 0
    assert subset.unplaced_headings == 0


def test_list_command_prints_the_arms_and_the_ones_not_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    for name in (
        "docling",
        "docling-formula",
        "mineru-basic",
        "pymupdf4llm",
        "marker",
        "nougat",
        "olmocr",
        "mathpix",
    ):
        assert name in out
    assert "not run" in out or "not set up" in out or "ready" in out

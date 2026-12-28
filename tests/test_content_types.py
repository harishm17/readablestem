"""The content-feature data model (core/types.py, pipeline 0.4.0): every new field has a
default so stored results load, the validators refuse what must never reach the output,
and `grid_problems` reports structural problems as content-free codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from readablestem.core.types import (
    GRID_PROBLEMS,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    DocumentResult,
    Element,
    Kind,
    Link,
    TableCell,
    TableGrid,
    grid_problems,
    is_safe_href,
)
from work_support import cpu_limit

FIXTURE = Path(__file__).parent / "fixtures" / "assemble" / "sample_document.json"


def cell(row: int, col: int, text: str = "x", **kw) -> TableCell:
    return TableCell(row=row, col=col, text=text, **kw)


# --------------------------------------------------------------------------- stored results


def test_a_result_stored_before_the_content_features_loads_with_defaults():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    stored = {
        "pipeline_version": "0.3.0",
        "title": data["title"],
        "lang": data["lang"],
        "elements": data["elements"],
        "fixes": data["fixes"],
        "stats": {"pages": 2, "cost_usd": 0.0, "latency_ms": 0, "model_calls": 0},
    }
    result = DocumentResult.model_validate(stored)
    assert result.notices == [] and result.source_facts is None
    assert result.lang_source == "default"
    for element in result.elements:
        assert element.table is None and element.links == []
        assert element.lang is None
    for fix in result.fixes:
        assert fix.table is None
        if fix.figure is not None:
            assert fix.figure.long_description is None and fix.figure.data_table is None
            assert fix.figure.data_basis is None and fix.figure.colour_only is False


# --------------------------------------------------------------------------- tables


@pytest.mark.parametrize(
    ("grid", "codes"),
    [
        (TableGrid(rows=1, cols=1), ["no_cells", "grid_hole"]),
        (
            TableGrid(rows=2, cols=2, cells=[cell(0, 0), cell(0, 1), cell(1, 0), cell(1, 1)],
                      header_cols=1),
            ["data_in_header_cols"],
        ),
    ],
)  # fmt: skip
def test_grid_problems_name_each_problem(grid, codes):
    assert grid_problems(grid) == codes
    assert set(codes) <= set(GRID_PROBLEMS)


def test_a_hostile_grid_is_judged_quickly():
    """Thousands of cells each spanning the whole grid: reported, not measured."""
    big = TableCell(row=0, col=0, row_span=MAX_TABLE_ROWS, col_span=MAX_TABLE_COLS)
    grid = TableGrid(rows=MAX_TABLE_ROWS, cols=MAX_TABLE_COLS, cells=[big] * 5000)
    with cpu_limit(2):
        assert "cells_overlap" in grid_problems(grid)


# --------------------------------------------------------------------------- links, colour, lang


@pytest.mark.parametrize(
    "href",
    [
        "javascript:alert(1)",
        "#p1-e3",
        "",
    ],
)
def test_any_other_link_target_is_refused(href):
    assert not is_safe_href(href)
    with pytest.raises(ValidationError):
        Link(start=0, end=4, kind="uri", href=href)


def test_links_carry_exactly_one_kind_of_target():
    assert Link(start=0, end=4, kind="crossref", target_id="p2-e3").target_id == "p2-e3"
    assert Link(start=0, end=4, kind="internal", target_id="p5-e0").href is None
    with pytest.raises(ValidationError):
        Link(start=0, end=4, kind="uri")
    with pytest.raises(ValidationError):
        Link(start=0, end=4, kind="typed", href="ftp://example.org/a")
    with pytest.raises(ValidationError):
        Link(start=0, end=4, kind="crossref")
    with pytest.raises(ValidationError):
        Link(start=0, end=4, kind="internal", target_id="p1-e1", href="https://example.org")
    with pytest.raises(ValidationError):
        Link(start=0, end=4, kind="uri", href="https://example.org", target_id="p1-e1")


@pytest.mark.parametrize("lang", ["fr", "pt-BR", "zh-Hant-TW", "de-CH-1996"])
def test_a_passage_language_is_a_language_tag(lang):
    assert Element(id="p1-e0", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 1, 1), order=0, lang=lang)


@pytest.mark.parametrize("lang", ["", "f", "fr fr", 'fr" onload="x', "fran\u00e7ais"])
def test_anything_else_is_not_a_language(lang):
    with pytest.raises(ValidationError):
        Element(id="p1-e0", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 1, 1), order=0, lang=lang)


# --------------------------------------------------------------------------- notices, facts

"""Image pages (ADR 0007): the structured output, how its blocks become elements and fixes,
the review tiers, the headings, the call and its failure paths.

No model is asked: `FakeVisionClient` answers with the payloads below. The page pictures are
generated (a scan is a page rendered to a JPEG and set in a PDF with nothing else on it).
"""

from __future__ import annotations

import re
from typing import Any

from image_page_support import block, cell, math, scan_pdf, text
from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded, InMemorySpendGuard, JobBudget
from readablestem.core.types import (
    Element,
    Fix,
    Kind,
)
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import heading_step, image_page, layout
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.image_page import ImagePageOutput

BOX = (0.0, 0.0, 612.0, 792.0)


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def parsed(*blocks: dict[str, Any]) -> ImagePageOutput:
    return ImagePageOutput.model_validate({"blocks": list(blocks)})


def build(*blocks: dict[str, Any], png: bytes | None = None) -> image_page.Built:
    built = image_page.build(0, parsed(*blocks), box=BOX, png=png)
    assert built is not None
    return built


def by_kind(built: image_page.Built, kind: Kind) -> list[Element]:
    return [e for e in built.elements if e.kind is kind]


# -------------------------------------------------------------------- text blocks and tiers


def test_a_forbidden_latex_command_never_becomes_mathml():
    built = build(block("paragraph", runs=[text("x"), math("\\input{/etc/passwd}")]))
    assert by_kind(built, Kind.EQUATION) == []
    assert built.fixes[by_kind(built, Kind.PARAGRAPH)[0].id].review == "required"


def test_text_from_the_model_cannot_fake_an_equation_marker():
    built = build(block("paragraph", runs=[text("See \u27e6p1-e9\u27e7 and\u200b more\x00.")]))
    [paragraph] = by_kind(built, Kind.PARAGRAPH)
    assert "\u27e6" not in (paragraph.text or "") and "\u27e7" not in (paragraph.text or "")
    assert "\u301ap1-e9\u301b" in (paragraph.text or "")
    assert "\u200b" not in (paragraph.text or "") and "\x00" not in (paragraph.text or "")


# -------------------------------------------------------------------------- headings


def heading_fixes(*blocks: dict[str, Any]) -> tuple[image_page.Built, list[Fix]]:
    built = build(*blocks)
    headings = by_kind(built, Kind.HEADING)
    fixes = heading_step.heading_fixes(headings)
    image_page.tier_headings(fixes, headings)
    return built, fixes


# ----------------------------------------------------------------------------- the call


def renders(pdf: bytes, pages: list[int]) -> dict[int, Any]:
    return {n: (lambda n=n: layout.render_page(pdf, n, dpi=60)) for n in pages}


def fake(payload: dict[str, Any] | None, **kw: Any) -> FakeVisionClient:
    return FakeVisionClient(responders={"image_page": lambda request: payload}, **kw)


GOOD = {"blocks": [block("paragraph", runs=[text("Hello page.")])]}


def test_a_budget_refusal_stops_the_pass_and_the_pages_before_it_stay():
    pdf = scan_pdf(3)
    guard = InMemorySpendGuard(cap_usd=0.02)
    budget = JobBudget(guard=guard, max_usd=0.02, max_calls=100)
    client = fake(GOOD, budget=budget)
    result = image_page.run(client, settings(), renders(pdf, [0, 1, 2]), concurrency=1)
    assert isinstance(result.stopped, BudgetExceeded)
    outcomes = {n: r.outcome for n, r in result.reads.items()}
    assert "budget_exceeded" in outcomes.values()
    assert set(outcomes) == {0, 1, 2}


def test_a_cell_with_a_span_of_zero_does_not_cost_the_page():
    # The provider's decoder does not enforce bounds: Haiku once wrote col_span 0.
    odd = cell("x", "none", col_span=0, row_span=-1)
    built = build(
        block("table", rows=[{"cells": [cell("h", "col"), cell("g", "col")]}, {"cells": [odd]}]),
        block("paragraph", runs=[text("Still here.")]),
    )
    fix = built.fixes[by_kind(built, Kind.TABLE)[0].id]
    assert fix.table is not None and fix.table.grid.cells
    assert all(c.row_span >= 1 and c.col_span >= 1 for c in fix.table.grid.cells)


def test_values_a_scanned_figure_prints_reach_the_student_as_its_table() -> None:
    # The numbers printed on a chart of a scan are content, as the page's words are; a figure
    # that prints none has no table.
    rows = [
        {"cells": [cell("Year", "col"), cell("Sales (units)", "col")]},
        {"cells": [cell("2019", "row"), cell("4817")]},
        {"cells": [cell("2020", "row"), cell("5926")]},
    ]
    built = build(
        block("figure", description="Bar chart of sales by year.", rows=rows, y0=200, y1=400),
        block("figure", description="A cart on a ramp.", y0=450, y1=600),
    )
    charts, cart = (built.fixes[e.id] for e in by_kind(built, Kind.FIGURE) if e.id in built.fixes)
    assert charts.figure is not None and charts.figure.data_basis == "printed"
    assert cart.figure is not None and cart.figure.data_table is None
    page = render_html(
        title="T",
        lang="en",
        elements=built.elements,
        fixes=list(built.fixes.values()),
        crops={e.id: b"" for e in built.elements},
    )
    assert "5926" in page and "4817" in page


def test_a_list_item_holding_only_a_nested_list_keeps_its_label() -> None:
    built = build(
        block("list_item", marker="1.", level=1, y0=100, y1=120),
        block("list_item", marker="(i)", level=2, runs=[text("First part words here.")]),
        block("list_item", marker="(ii)", level=2, runs=[text("Second part words here.")]),
    )
    page = render_html(title="T", lang="en", elements=built.elements, fixes=[], crops={})
    lists = re.findall(r"<(?:ol|ul)\b[^>]*><li id=.*?</(?:ol|ul)>", page, flags=re.S)
    assert len(lists) == 1
    words = re.sub(r"<[^>]+>", " ", lists[0]).split()
    assert words[:3] == ["1.", "(i)", "First"] and "(ii)" in words

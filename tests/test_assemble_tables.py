"""assemble: TABLE elements (pipeline.assemble_tables) and the inline-text seam.

A rebuilt table is written as a scrollable, named <table>; anything else keeps the image
of the table, flagged like an equation that was not converted. Documents without tables
are written exactly as before (no table CSS either).
"""

from __future__ import annotations

import re

import pymupdf
import pytest

from readablestem.core.types import (
    Element,
    Fix,
    Kind,
    Status,
    TableCell,
    TableFix,
    TableGrid,
)
from readablestem.pipeline import html_checks
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.assemble_tables import TABLE_NOT_CONVERTED_ALT, TABLE_NOTE
from readablestem.pipeline.html_checks import static_checks
from readablestem.pipeline.notices import from_fixes
from readablestem.pipeline.student_sheet import TABLE as TABLE_CSS


def png() -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 20), False)
    pixmap.set_rect(pixmap.irect, (20, 20, 20))
    return pixmap.tobytes("png")


def grid(caption: str | None = "Table 1 Free fall.") -> TableGrid:
    cells = [
        TableCell(row=0, col=0, text="Time (s)", header="col"),
        TableCell(row=0, col=1, text="Speed (m/s)", header="col"),
        TableCell(row=1, col=0, text="1"),
        TableCell(row=1, col=1, text="9.8"),
    ]
    return TableGrid(rows=2, cols=2, cells=cells, header_rows=1, caption=caption, source="model")


def table_element(eid: str = "p1-e1", order: int = 1, caption: str | None = None) -> Element:
    return Element(
        id=eid,
        kind=Kind.TABLE,
        page=0,
        bbox=(72, 100, 300, 200),
        order=order,
        caption=caption,
        table=grid(caption).model_copy(update={"source": "local"}),
    )


def heading() -> Element:
    return Element(id="p1-e0", kind=Kind.HEADING, page=0, bbox=(72, 72, 300, 90), order=0,
                   text="Results")  # fmt: skip


def table_fix(eid: str = "p1-e1", status: Status = Status.ACCEPTED, **kw) -> Fix:
    return Fix(element_id=eid, kind=Kind.TABLE, status=status, **kw)


def render(elements: list[Element], fixes: list[Fix], crops: dict[str, bytes] | None = None):
    return render_html(title="Tables", lang="en", elements=elements, fixes=fixes, crops=crops or {})


def heard(html: str) -> str:
    """The page's words as a screen reader gets them: no tags, nothing aria-hidden."""
    shown = re.sub(r'<(\w+)[^>]*aria-hidden="true"[^>]*>.*?</\1>', "", html, flags=re.S)
    return re.sub(r"<[^>]+>", "", shown)


def table_names(html: str) -> list[str | None]:
    """What a screen reader calls each table: its caption, else its label."""
    names = []
    for table in re.finditer(r"<table([^>]*)>(?:<caption[^>]*>(.*?)</caption>)?", html, re.S):
        label = re.search(r'aria-label="([^"]*)"', table.group(1))
        names.append(table.group(2) or (label.group(1) if label else None))
    return names


# --------------------------------------------------------------------------- rebuilt tables


def wide_grid(caption: str | None = "Table 2 Planets.") -> TableGrid:
    """Seven columns of long words: far wider than a phone screen."""
    names = ["Planet", "Distance", "Diameter", "Temperature", "Gravitation", "Atmosphere", "Moons"]
    cells = [TableCell(row=0, col=c, text=name, header="col") for c, name in enumerate(names)]
    cells += [TableCell(row=1, col=c, text=f"value{c}") for c in range(len(names))]
    return TableGrid(rows=2, cols=len(names), cells=cells, header_rows=1, caption=caption)


def test_a_rebuilt_table_is_a_table_in_a_scroll_box():
    html = render([heading(), table_element()], [table_fix(table=TableFix(grid=grid()))])
    assert (
        '<div class="table-scroll" id="p1-e1"><table><caption id="p1-e1-caption">'
        "Table 1 Free fall.</caption>"
    ) in html
    assert '<th scope="col">Time (s)</th>' in html
    assert all(c.passed for c in static_checks(html)), static_checks(html)
    assert "could not be converted" not in html  # the student note: nothing is a picture
    # A blank in a cell is said "blank" and its underscores are not read, as in a paragraph.
    cells = [*grid().cells[:3], TableCell(row=1, col=1, text="1. ____ Decomposer")]
    blank = grid().model_copy(update={"cells": cells})
    html = render([table_element()], [table_fix(table=TableFix(grid=blank))])
    assert heard(html).count("1. blank Decomposer") == 1


# --------------------------------------------------------------------------- kept as an image


def test_a_table_not_rebuilt_keeps_its_image_flagged():
    element = table_element(caption="Table 1 Free fall.")
    fix = table_fix(status=Status.FAILED, reason="table_not_rebuilt")
    html = render([element], [fix], {"p1-e1": png()})
    assert (
        '<div class="flagged" id="p1-e1" data-status="failed" data-reason="table_not_rebuilt">'
        in html
    )
    assert f'alt="{TABLE_NOT_CONVERTED_ALT}"' in html and 'width="304" height="133"' in html
    assert "<figcaption>Table 1 Free fall.</figcaption>" in html
    assert f'<span class="flag-label" aria-hidden="true">Not converted.</span> {TABLE_NOTE}' in html
    assert "<table>" not in html and TABLE_CSS not in html
    assert all(c.passed for c in static_checks(html))
    # The student note says how many parts are pictures.
    assert "1 item could not be converted and is shown as a picture of the original" in html


@pytest.mark.parametrize(
    ("fix", "reason"),
    [
        (None, "no_fix"),
    ],
)
def test_anything_but_a_usable_rebuilt_table_keeps_the_image(fix, reason):
    html = render([table_element()], [fix] if fix else [], {"p1-e1": png()})
    assert TABLE_NOT_CONVERTED_ALT in html and "<table>" not in html
    if reason:
        assert f'data-reason="{reason}"' in html
    else:
        assert "data-reason" not in html


def text_fix(rows: list[list[str]], caption: str | None = None) -> Fix:
    cells = [
        TableCell(row=r, col=c, text=t) for r, row in enumerate(rows) for c, t in enumerate(row)
    ]
    grid = TableGrid(
        rows=len(rows), cols=len(rows[0]), cells=cells, is_data=False, source="local",
        caption=caption,
    )  # fmt: skip
    return table_fix(table=TableFix(grid=grid), review="optional")


def continued_part(*, header: bool, cols: int = 2) -> tuple[Element, Fix]:
    """The part of a table on the next page, as the table step wrote it: no header row unless
    the page printed it again."""
    head = [
        TableCell(row=0, col=c, text=("Time (s)", "Speed (m/s)")[c], header="col") for c in (0, 1)
    ]
    body = [TableCell(row=int(header), col=c, text=str(c + 2)) for c in range(cols)]
    rows = 1 + int(header)
    cells = [*(head if header else []), *body]
    part = TableGrid(rows=rows, cols=cols, cells=cells, header_rows=int(header))
    element = table_element("p2-e1", 2).model_copy(
        update={"page": 1, "reasons": ["continued from previous page"]}
    )
    return element, table_fix("p2-e1", table=TableFix(grid=part))


@pytest.mark.parametrize(
    ("header", "cols", "named", "said"),
    [
        (False, 2, 2, False),  # the part has no header: the first part's is carried
    ],
)
def test_a_table_that_goes_on_from_the_page_before_names_its_columns(header, cols, named, said):
    first = table_element()
    second, second_fix = continued_part(header=header, cols=cols)
    fixes = [table_fix(table=TableFix(grid=grid())), second_fix]
    html = render([first, second], fixes)
    assert html.count('<th scope="col">Time (s)</th>') == named
    # The part is named as the table it goes on from, not a second bare "Table".
    assert table_names(html) == ["Table 1 Free fall.", "Table 1 Free fall., continued"]
    codes = [n.code for n in from_fixes([first, second], fixes, long_descriptions=False)]
    assert ("table_header_missing" in codes) is said
    # The review card shows the part's own grid, so a carried header is said there too.
    assert ("table_header_carried" in codes) is (named == 2 and not header)


# --------------------------------------------------------------------------- html checks

TABLE_RULES = [
    "html.table_headers",
    "html.table_header_scope",
    "html.table_header_text",
    "html.table_caption",
    "html.table_layout",
]


def page(body: str) -> str:
    return (
        '<!doctype html><html lang="en"><head><title>T</title></head>'
        f"<body><main><h1>T</h1>{body}</main></body></html>"
    )


def table_failures(html: str) -> list[str | None]:
    return [c.code for c in static_checks(html) if not c.passed and c.name in TABLE_RULES]


@pytest.mark.parametrize(
    ("body", "codes"),
    [
        ("<table><tr><td>1</td><td>2</td></tr></table>", ["table_no_headers"]),
        (
            '<p>Table IV. Source parameters.</p><table><tr><th scope="col">A</th></tr>'
            "<tr><td>1</td></tr></table>",
            ["table_caption_missing"],
        ),
    ],
)
def test_table_rules_fail_on_broken_tables(body, codes):
    assert table_failures(page(body)) == codes


# --------------------------------------------------------------------------- browser


@pytest.mark.browser
def test_axe_finds_no_problems_with_tables_rebuilt_or_kept():
    pytest.importorskip("playwright.sync_api")
    elements = [
        heading(),
        table_element("p1-e1", 1),
        table_element("p1-e2", 2, caption="Table 2 Kept."),
        table_element("p1-e3", 3),
    ]
    fixes = [
        table_fix("p1-e1", table=TableFix(grid=grid())),
        table_fix("p1-e2", status=Status.FAILED, reason="table_not_rebuilt"),
        table_fix("p1-e3", table=TableFix(grid=wide_grid(caption=None))),
    ]
    html = render(elements, fixes, {"p1-e2": png()})
    checks = html_checks.axe_checks(html)
    if checks == [html_checks.AXE_SKIPPED]:
        pytest.skip("Chromium for Playwright is not installed")
    assert checks == [html_checks.Check(name="axe", passed=True)]


MEASURE = """() => ({
  page: [document.documentElement.scrollWidth, document.documentElement.clientWidth],
  tables: [...document.querySelectorAll('.table-scroll')].map((box) => ({
    id: box.id,
    overflows: box.scrollWidth > box.clientWidth + 1,
    focusable: box.tabIndex === 0,
  })),
})"""


@pytest.mark.browser
def test_at_320_px_a_wide_table_scrolls_in_its_focusable_box_and_the_page_does_not():
    sync_api = pytest.importorskip("playwright.sync_api")
    elements = [heading(), table_element("p1-e1", 1), table_element("p1-e2", 2)]
    fixes = [
        table_fix("p1-e1", table=TableFix(grid=grid())),
        table_fix("p1-e2", table=TableFix(grid=wide_grid())),
    ]
    html = render(elements, fixes)
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except sync_api.Error:
            pytest.skip("Playwright's Chromium is not installed")
        try:
            page = browser.new_page(viewport={"width": 320, "height": 640})
            page.set_content(html)
            facts = page.evaluate(MEASURE)
            stops = []  # what Tab visits: the skip link, the notice's link, then the content
            for _ in range(6):
                page.keyboard.press("Tab")
                stops.append(page.evaluate("() => document.activeElement.id"))
        finally:
            browser.close()
    scroll_width, client_width = facts["page"]
    assert scroll_width <= client_width, facts["page"]
    assert facts["tables"] == [
        {"id": "p1-e1", "overflows": False, "focusable": False},
        {"id": "p1-e2", "overflows": True, "focusable": True},
    ]
    assert "p1-e2" in stops and "p1-e1" not in stops  # only the wide table is a tab stop


@pytest.mark.parametrize(
    ("text", "flat"),
    [
        ("K = \u00b92mv\u00b2", True),  # a stacked 1/2 (raised 1, baseline 2)
        ("Ethanol", False),
    ],
)
def test_flattened_maths_in_the_grid_read_from_the_pdf(text, flat):
    from readablestem.pipeline.assemble_tables import flattened_maths

    assert flattened_maths(TableCell(row=0, col=0, text=text)) is flat

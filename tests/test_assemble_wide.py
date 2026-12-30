"""Wide display equations scroll inside their own box, not the page (WCAG 1.4.10).

A display equation cannot wrap, so on a 320 CSS px screen a long one used to widen the
whole document. `.equation` now scrolls sideways, and the equations that may be too wide
for a phone (`assemble.estimate_width_em` >= `WIDE_EQUATION_EM`) are named tab stops so
keyboard users can scroll them too. The browser tests check that against Chromium's
real layout, for synthetic equations and for every equation in the gold set.
"""

from __future__ import annotations

import pytest

from readablestem.core.types import (
    Element,
    EquationFix,
    FigureFix,
    Fix,
    Kind,
    Run,
    Status,
    TableCell,
    TableFix,
    TableGrid,
    inline_marker,
)
from readablestem.pipeline.assemble import (
    render_html,
)
from readablestem.pipeline.html_checks import axe_checks

SHORT = "<math><mi>v</mi><mo>=</mo><mfrac><mi>d</mi><mi>t</mi></mfrac></math>"


def long_sum(terms: int = 40) -> str:
    """a_1 + a_2 + ... : far wider than a phone screen."""
    body = "<mo>+</mo>".join(f"<msub><mi>a</mi><mn>{i}</mn></msub>" for i in range(1, terms + 1))
    return f"<math><mrow>{body}</mrow></math>"


def document(mathmls: list[str], labels: list[str | None] | None = None) -> str:
    labels = labels or [None] * len(mathmls)
    elements, fixes = [], []
    for i, (mathml, label) in enumerate(zip(mathmls, labels, strict=True)):
        eid = f"p1-e{i}"
        elements.append(
            Element(id=eid, kind=Kind.EQUATION, page=0, bbox=(0, i, 1, i + 1), order=i,
                    display="block", equation_label=label)
        )  # fmt: skip
        fixes.append(
            Fix(element_id=eid, kind=Kind.EQUATION, status=Status.ACCEPTED, confidence=0.95,
                equation=EquationFix(latex="x", mathml=mathml, speech="x", display="block"))
        )  # fmt: skip
    return render_html(title="Wide", lang="en", elements=elements, fixes=fixes, crops={})


def paragraph_with(mathmls: list[str]) -> str:
    """One paragraph with each MathML as an inline equation in it."""
    ids = [f"p1-e{i + 1}" for i in range(len(mathmls))]
    text = "The sum " + " and ".join(inline_marker(i) for i in ids) + " is long."
    elements = [Element(id="p1-e0", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 1, 1), order=0,
                        text=text)]  # fmt: skip
    fixes = []
    for order, (eid, mathml) in enumerate(zip(ids, mathmls, strict=True), start=1):
        elements.append(
            Element(id=eid, kind=Kind.EQUATION, page=0, bbox=(0, 0, 1, 1), order=order,
                    display="inline", parent_id="p1-e0")
        )  # fmt: skip
        fixes.append(
            Fix(element_id=eid, kind=Kind.EQUATION, status=Status.ACCEPTED, confidence=0.95,
                equation=EquationFix(latex="x", mathml=mathml, speech="x", display="inline"))
        )  # fmt: skip
    return render_html(title="Wide", lang="en", elements=elements, fixes=fixes, crops={})


def nested_items(mathml: str) -> str:
    """Items inside items with the page's own markers; the innermost holds the MathML."""
    elements = [
        Element(id=f"p1-e{i}", kind=Kind.LIST_ITEM, page=0, bbox=(0, i, 1, i + 1), order=i,
                list_level=i + 1, list_marker="(a)", list_ordered=True,
                text=inline_marker("p1-e9") if i == 2 else "words")
        for i in range(3)
    ]  # fmt: skip
    elements.append(Element(id="p1-e9", kind=Kind.EQUATION, page=0, bbox=(0, 2, 1, 3), order=9,
                            display="inline", parent_id="p1-e2"))  # fmt: skip
    equation = EquationFix(latex="x", mathml=mathml, speech="x", display="inline")
    fix = Fix(element_id="p1-e9", kind=Kind.EQUATION, status=Status.ACCEPTED, confidence=0.95,
              equation=equation)  # fmt: skip
    return render_html(title="Wide", lang="en", elements=elements, fixes=[fix], crops={})


def handwriting_in_a_wide_table() -> str:
    words = "handwritten"
    cells = [TableCell(row=r, col=c, text=words, header="col" if r == 0 else None,
                       runs=[Run(start=0, end=len(words), kind="handwritten")] if r else [])
             for r in range(2) for c in range(6)]  # fmt: skip
    table = Element(id="p1-e0", kind=Kind.TABLE, page=0, bbox=(0, 0, 400, 100), order=0)
    grid = TableGrid(rows=2, cols=6, cells=cells, header_rows=1)
    fix = Fix(element_id="p1-e0", kind=Kind.TABLE, status=Status.ACCEPTED, confidence=0.95,
              table=TableFix(grid=grid))  # fmt: skip
    return render_html(title="Wide", lang="en", elements=[table], fixes=[fix], crops={})


def described_figure(latex: str) -> str:
    """A figure whose long description holds the formula."""
    figure = Element(id="p1-e0", kind=Kind.FIGURE, page=0, bbox=(0, 0, 9, 9), order=0)
    proposal = FigureFix(alt="A sum.", long_description=rf"It shows \({latex}\) in full.")
    fix = Fix(element_id="p1-e0", kind=Kind.FIGURE, status=Status.ACCEPTED, confidence=0.95,
              figure=proposal)  # fmt: skip
    html = render_html(title="Wide", lang="en", elements=[figure], fixes=[fix], crops={})
    return html.replace("<details", "<details open")


# --------------------------------------------------------------------------- Chromium


MEASURE = """() => ({
  page: [document.documentElement.scrollWidth, document.documentElement.clientWidth],
  equations: [...document.querySelectorAll('.equation')].map((box) => ({
    id: box.id,
    overflows: box.scrollWidth > box.clientWidth + 1,
    focusable: box.tabIndex === 0,
    role: box.getAttribute('role'),
    name: box.getAttribute('aria-label'),
  })),
})"""


def in_chromium(
    html: str,
    script: str,
    *,
    focus: str | None = None,
    keys: list[str] | None = None,
    until: str | None = None,
    width: int = 320,
    media: str | None = None,
):
    """`script`'s result before and after the keyboard. `focus` is a JavaScript condition:
    Tab is pressed until it holds (the skip link and the notice's link come first, and how
    many links the page opens with is not what these tests are about)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except sync_api.Error:
            pytest.skip("Playwright's Chromium is not installed")
        try:
            page = browser.new_page(viewport={"width": width, "height": 640})
            if media:
                page.emulate_media(media=media)
            page.set_content(html)
            before = page.evaluate(script)
            for _ in range(8 if focus else 0):
                page.keyboard.press("Tab")
                if page.evaluate(focus):
                    break
            else:
                if focus:
                    raise AssertionError(f"Tab never reached: {focus}")
            for key in keys or []:
                page.keyboard.press(key)
            if until:  # keyboard scrolling is smooth, so it ends a little later
                page.wait_for_function(until, timeout=5000)
            return before, page.evaluate(script)
        finally:
            browser.close()


def on_paper(html: str) -> list[tuple[bool, bool]]:
    """Of each equation's box on Letter with 1 in margins: is it cut, and does its note show?"""
    script = """() => [...document.querySelectorAll('.equation, .equation-scroll')].map((box) => {
      const note = getComputedStyle(box, '::after');
      return [box.scrollWidth > box.clientWidth + 1,
              note.content !== 'none' && note.display !== 'none' && parseFloat(note.width) > 0];
    })"""
    return [tuple(box) for box in in_chromium(html, script, media="print", width=624)[0]]


@pytest.mark.browser
def test_a_wide_equation_scrolls_in_its_box_and_the_page_does_not():
    html = document([SHORT, long_sum(), long_sum()], [None, None, "(2.4)"])
    facts, _ = in_chromium(html, MEASURE)
    scroll_width, client_width = facts["page"]
    assert scroll_width <= client_width, facts["page"]  # no sideways scrolling of the page
    by_id = {e["id"]: e for e in facts["equations"]}
    assert not by_id["p1-e0"]["overflows"] and not by_id["p1-e0"]["focusable"]
    for eid, name in (("p1-e1", "Equation"), ("p1-e2", "Equation (2.4)")):
        assert by_id[eid] == {
            "id": eid, "overflows": True, "focusable": True, "role": "group", "name": name,
        }  # fmt: skip


@pytest.mark.browser
@pytest.mark.parametrize(
    "html",
    [
        nested_items(long_sum(5)),
        handwriting_in_a_wide_table(),
        described_figure("+".join(f"a_{{{i}}}" for i in range(1, 18))),
    ],
    ids=["a formula in a narrow list item", "handwriting in a wide table", "a description"],
)
def test_the_page_stays_as_wide_as_the_phone_and_paper_cuts_nothing(html: str):
    facts, _ = in_chromium(html, MEASURE)
    scroll_width, client_width = facts["page"]
    assert scroll_width <= client_width
    assert not any(cut for cut, _ in on_paper(html))


@pytest.mark.browser
def test_an_equation_cut_on_paper_always_has_its_note_and_no_other_has():
    """Whatever the estimate says, which takes every letter to be as wide as the next."""

    def row(letter: str, count: int) -> str:
        return f"<math><mrow>{f'<mi>{letter}</mi>' * count}</mrow></math>"

    wide, thin = [row("m", n) for n in range(18, 60, 6)], [row("i", n) for n in (20, 60, 100)]
    boxes = [
        *on_paper(document([*wide, *thin, SHORT, long_sum()])),
        *on_paper(document(wide, ["(2.4)"] * len(wide))),
        *on_paper(paragraph_with([*wide, *thin])),
        *on_paper(nested_items(wide[-1])),
    ]
    assert [note for _, note in boxes] == [cut for cut, _ in boxes]
    assert {cut for cut, _ in boxes} == {True, False}


@pytest.mark.browser
def test_the_keyboard_reaches_and_scrolls_a_wide_equation():
    html = document([long_sum()])
    script = """() => [document.activeElement.id,
                       document.getElementById('p1-e0').scrollLeft]"""
    scrolled = "document.getElementById('p1-e0').scrollLeft > 0"
    before, after = in_chromium(
        html,
        script,
        focus="document.activeElement.id === 'p1-e0'",
        keys=["ArrowRight"],
        until=scrolled,
    )
    assert before == ["", 0]
    assert after[0] == "p1-e0" and after[1] > 0


@pytest.mark.browser
def test_axe_finds_no_problems_with_wide_equations():
    checks = axe_checks(document([SHORT, long_sum()], [None, "2.4"]))
    if len(checks) == 1 and checks[0].code == "skipped":
        pytest.skip("axe-core needs Playwright and its Chromium")
    assert [c.name for c in checks] == ["axe"] and checks[0].passed
    checks = axe_checks(paragraph_with([SHORT, long_sum()]))
    if len(checks) == 1 and checks[0].code == "skipped":
        pytest.skip("axe-core needs Playwright and its Chromium")
    assert [c.name for c in checks] == ["axe"] and checks[0].passed

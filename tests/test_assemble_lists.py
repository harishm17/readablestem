"""assemble.render_html: list items as nested <ul>/<ol>, and equation numbers."""

from __future__ import annotations

import re

import pytest

from readablestem.core.types import Element, EquationFix, Fix, Kind, Status, inline_marker
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.html_checks import axe_checks

MATHML = '<math display="inline"><mi>x</mi><mo>=</mo><mn>5</mn></math>'


def item(index: int, marker: str, text: str, *, level: int = 1, ordered=None) -> Element:
    own = marker.split()[-1]
    is_ordered = ordered if ordered is not None else own not in ("\u2022", "\u2013", "\u25b6")
    return Element(
        id=f"p1-e{index}",
        kind=Kind.LIST_ITEM,
        page=0,
        bbox=(72, 100 + 15 * index, 300, 110 + 15 * index),
        order=index,
        text=text,
        list_marker=marker,
        list_ordered=is_ordered,
        list_level=level,
    )


def equation(index: int, *, display: str = "block", parent: str | None = None, label=None):
    return Element(
        id=f"p1-e{index}",
        kind=Kind.EQUATION,
        page=0,
        bbox=(100, 0, 200, 20),
        order=index,
        text="x = 5",
        display=display,  # type: ignore[arg-type]
        parent_id=parent,
        equation_label=label,
    )


def accepted(element: Element, display: str = "block") -> Fix:
    mathml = MATHML.replace('display="inline"', f'display="{display}"')
    return Fix(
        element_id=element.id,
        kind=Kind.EQUATION,
        status=Status.ACCEPTED,
        confidence=0.95,
        equation=EquationFix(latex="x = 5", mathml=mathml, speech="x equals 5", display=display),  # type: ignore[arg-type]
    )


def body(elements: list[Element], fixes: list[Fix] | None = None) -> str:
    html = render_html(title="T", lang="en", elements=elements, fixes=fixes or [], crops={})
    main = html.split("<main>", 1)[1].split("</main>", 1)[0]
    main = re.sub(r'<section id="checked-notice".*?</section>', "", main, flags=re.S)  # SW7
    main = re.sub(r'<section id="about-conversion".*?</section>', "", main, flags=re.S)
    main = re.sub(r"<h1[^>]*>T</h1>", "", main, count=1)  # the title, the page's one H1 (SW6c)
    return "".join(line.strip() for line in main.splitlines())


def list_tags(html: str) -> str:
    """Only the list markup: <ul>, <ol ...>, <li>, their ends, and printed markers."""
    return "".join(
        re.findall(r"</?(?:ul|ol|li)\b[^>]*>|<span class=\"list-marker\">[^<]*</span>", html)
    )


# ---------------------------------------------------------------- ul / ol


def test_bullets_become_one_unordered_list_with_the_item_ids():
    html = body([item(0, "\u2022", "Measure the ramp."), item(1, "\u2022", "Time the cart.")])
    assert html == (
        '<ul><li id="p1-e0">Measure the ramp.</li><li id="p1-e1">Time the cart.</li></ul>'
    )


@pytest.mark.parametrize(
    ("markers", "open_tag"),
    [
        (["1.", "2.", "3."], "<ol>"),
        (["IV.", "V."], '<ol type="I" start="4">'),
    ],
)
def test_regular_ordered_markers_use_the_browser_numbering(markers, open_tag):
    html = body([item(i, m, f"Item {i}") for i, m in enumerate(markers)])
    assert html.startswith(open_tag) and "list-marker" not in html
    assert html.count("<li") == len(markers)


@pytest.mark.parametrize(
    "markers",
    [
        ["(a)", "(b)", "(c)"],  # the browser cannot print brackets
        ["1. (i)", "(ii)"],  # an outer label kept before the first part's own: one list
        ["1. a.", "b.", "c."],  # the outer label is printed, not numbered away
        ["Q1 (a)", "(b)"],  # an outer label that is not a marker itself
        ["2. \u2022", "\u2022"],  # an outer label over bullets is printed too
    ],
)
def test_irregular_markers_are_printed_in_one_list(markers):
    html = body([item(i, m, f"Item {i}") for i, m in enumerate(markers)])
    assert html.count("<ol") + html.count("<ul") == 1
    words = re.sub(r"<[^>]+>", " ", html).split()
    assert words == [w for i, m in enumerate(markers) for w in [*m.split(), "Item", str(i)]]


def test_nested_levels_nest_inside_the_item_before_them():
    elements = [
        item(0, "1.", "The power rule."),
        item(1, "2.", "The product rule:"),
        item(2, "\u2013", "for two factors,", level=2),
        item(3, "\u2013", "for three factors.", level=2),
        item(4, "3.", "The chain rule."),
    ]
    assert list_tags(body(elements)) == (
        '<ol><li id="p1-e0"></li><li id="p1-e1"><ul><li id="p1-e2"></li><li id="p1-e3"></li>'
        '</ul></li><li id="p1-e4"></li></ol>'
    )


def test_a_block_that_stands_inside_an_item_is_drawn_inside_it():
    working = Element(
        id="p1-e1", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 9, 9), order=1, text="Hint.",
        item_level=1,
    )  # fmt: skip
    html = body([item(0, "1.", "Solve."), working, item(2, "2.", "Check.")])
    assert html.count("<ol") == 1 and html.count("<li") == 2
    assert html.index("Solve.") < html.index("Hint.") < html.index("</li>")


def test_list_item_text_is_escaped_and_its_inline_equations_are_placed():
    eq = equation(1, display="inline", parent="p1-e0")
    elements = [item(0, "a.", f"<b>Find</b> {inline_marker(eq.id)} now"), eq, item(2, "b.", "x")]
    html = body(elements, [accepted(eq, "inline")])
    assert "&lt;b&gt;Find&lt;/b&gt;" in html
    assert '<li id="p1-e0">&lt;b&gt;Find&lt;/b&gt; <math display="inline" id="p1-e1">' in html
    assert html.count('id="p1-e1"') == 1  # placed in the item, not repeated after it
    assert html.count("<ol") == 1  # the item's equation does not split the list


# ---------------------------------------------------------------- equation numbers


def test_an_equation_number_follows_its_maths_and_is_announced():
    eq = equation(0, label="(2.4)")
    html = body([eq], [accepted(eq)])
    assert html == (
        '<div class="equation equation-labelled" id="p1-e0"><math display="block">'
        "<mi>x</mi><mo>=</mo><mn>5</mn></math>"
        '<span class="equation-label"><span class="visually-hidden readablestem">Equation </span>'
        "(2.4)</span></div>"
    )


# ---------------------------------------------------------------- axe-core


@pytest.mark.browser
def test_axe_finds_no_problems_with_nested_lists_and_numbered_equations():
    eq = equation(4, label="(1)")
    inline = equation(6, display="inline", parent="p1-e5")
    elements = [
        item(0, "1.", "Measure the ramp."),
        item(1, "(a)", "with a tape", level=2),
        item(2, "(b)", "with a laser", level=2),
        item(3, "2.", "Time the cart."),
        eq,
        item(5, "\u2022", f"where {inline_marker(inline.id)} is the start"),
        inline,
    ]
    fixes = [accepted(eq), accepted(inline, "inline")]
    html = render_html(title="Lists", lang="en", elements=elements, fixes=fixes, crops={})
    checks = axe_checks(html)
    if checks == [] or (len(checks) == 1 and checks[0].code == "skipped"):
        pytest.skip("axe-core needs Playwright and its Chromium")
    assert [c.name for c in checks] == ["axe"] and checks[0].passed


# ---------------------------------------------------------------- layout in Chromium


def measure(html: str, width: int, script: str):
    """Run `script` on `html` in headless Chromium with a viewport `width` px wide."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except sync_api.Error:
            pytest.skip("Playwright's Chromium is not installed")
        try:
            page = browser.new_page(viewport={"width": width, "height": 600})
            page.set_content(html)
            return page.evaluate(script)
        finally:
            browser.close()


# 2-3's worked example: wider than a 320 px screen leaves beside a number.
WIDE_MATHML = (
    '<math display="block"><mi>v</mi><mo>=</mo><mfrac><mrow><mi>\u0394</mi><mi>d</mi></mrow>'
    "<mrow><mi>\u0394</mi><mi>t</mi></mrow></mfrac><mo>=</mo><mfrac><mrow><mn>2000</mn>"
    "<mtext> m</mtext><mo>\u2212</mo><mn>525</mn><mtext> m</mtext></mrow><mrow><mn>6.4</mn>"
    "<mtext> s</mtext><mo>\u2212</mo><mn>0.50</mn><mtext> s</mtext></mrow></mfrac><mo>=</mo>"
    "<mn>250</mn><mtext> m/s</mtext></math>"
)
INK_AND_LABEL = """() => {
  const math = document.querySelector('.equation-labelled > math');
  let ink = [Infinity, Infinity, -Infinity, -Infinity];
  for (const node of math.querySelectorAll('*')) {
    const r = node.getBoundingClientRect();
    if (r.width && r.height) {
      ink = [Math.min(ink[0], r.left), Math.min(ink[1], r.top),
             Math.max(ink[2], r.right), Math.max(ink[3], r.bottom)];
    }
  }
  const l = document.querySelector('.equation-label').getBoundingClientRect();
  return {ink, label: [l.left, l.top, l.right, l.bottom]};
}"""


@pytest.mark.browser
@pytest.mark.parametrize("width", [320, 1280])
def test_an_equation_number_is_never_drawn_over_its_maths(width):
    """At 320 px the flex row let the <math> box shrink below its content, which then
    spilled over the number ("250 m/s" painted on "2.4"): a WCAG 1.4.10 reflow failure.
    The number now wraps below the maths when both do not fit on one line."""
    eq = equation(0, label="2.4")
    fix = Fix(
        element_id=eq.id,
        kind=Kind.EQUATION,
        status=Status.ACCEPTED,
        confidence=0.95,
        equation=EquationFix(latex="v", mathml=WIDE_MATHML, speech="v", display="block"),
    )
    html = render_html(title="T", lang="en", elements=[eq], fixes=[fix], crops={})
    boxes = measure(html, width, INK_AND_LABEL)
    (x0, y0, x1, y1), (lx0, ly0, lx1, ly1) = boxes["ink"], boxes["label"]
    assert x1 <= lx0 or lx1 <= x0 or y1 <= ly0 or ly1 <= y0, boxes  # the boxes do not meet
    if width == 1280:
        assert lx0 >= x1 and ly0 < y1  # beside the maths when there is room

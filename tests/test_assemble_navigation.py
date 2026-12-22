"""Navigation in the output file: the skip link, the contents list, page markers, footnote
links (pipeline/navigation.py, docs/output.md "Navigation")."""

from __future__ import annotations

import re

import pytest

from readablestem.core.types import (
    Element,
    Fix,
    HeadingFix,
    Kind,
    Link,
    Status,
    TableCell,
    TableFix,
    TableGrid,
)
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.html_checks import axe_checks, static_checks


def block(
    index: int, kind: Kind, text: str, *, page: int = 0, order: int | None = None, **extra
) -> Element:
    return Element(
        id=f"p{page + 1}-e{index}",
        kind=kind,
        page=page,
        bbox=(72, 100 + 15 * index, 300, 110 + 15 * index),
        order=index if order is None else order,
        text=text,
        **extra,
    )


def heading(
    index: int, text: str, level: int = 1, *, page: int = 0, **extra
) -> tuple[Element, Fix]:
    element = block(index, Kind.HEADING, text, page=page, **extra)
    fix = Fix(
        element_id=element.id,
        kind=Kind.HEADING,
        status=Status.ACCEPTED,
        heading=HeadingFix(level=level, text=text),
    )
    return element, fix


def render(pairs: list[Element | tuple[Element, Fix]], **kwargs) -> str:
    elements = [p[0] if isinstance(p, tuple) else p for p in pairs]
    fixes = [p[1] for p in pairs if isinstance(p, tuple)]
    return render_html(title="Doc", lang="en", elements=elements, fixes=fixes, crops={}, **kwargs)


def numbered(pairs: list[Element | tuple[Element, Fix]]) -> list[Element | tuple[Element, Fix]]:
    """The same blocks with reading order one after the other."""
    out: list[Element | tuple[Element, Fix]] = []
    for order, pair in enumerate(pairs):
        element = pair[0] if isinstance(pair, tuple) else pair
        element = element.model_copy(update={"order": order})
        out.append((element, pair[1]) if isinstance(pair, tuple) else element)
    return out


def three_headings() -> list[Element | tuple[Element, Fix]]:
    return numbered(
        [
            heading(0, "Motion", 1),
            block(1, Kind.PARAGRAPH, "Intro."),
            heading(2, "Speed", 2),
            block(3, Kind.PARAGRAPH, "Speed text."),
            heading(4, "Velocity", 2),
        ]
    )


def contents_nav(html: str) -> str:
    match = re.search(r'<nav[^>]*aria-label="Contents".*?</nav>', html, re.S)
    assert match, "no contents list"
    return match.group(0)


# ----------------------------------------------------------------------------- skip link


def test_the_skip_link_comes_first_and_jumps_to_the_notice_or_the_h1_which_takes_focus():
    html = render([block(0, Kind.PARAGRAPH, "Hello.")])
    body = html.split("<body>", 1)[1]
    # nobody reviewed this page, so it opens with the notice: a link past it would hide it
    assert body.lstrip().startswith(
        '<a class="skip-link readablestem" href="#checked-notice">Skip to main content</a>'
    )
    # the notice and the page's one h1 take focus from a link (Firefox, VoiceOver) and are
    # not tab stops; nothing else carries a tabindex
    assert html.count('id="main-content"') == 1
    assert '<h1 id="main-content" tabindex="-1">Doc</h1>' in html
    assert re.findall(r"tabindex=\"[^\"]*\"", html) == ['tabindex="-1"'] * 2
    # with no notice (a person reviewed the page and nothing is a picture) the target is the
    # h1, and a heading that is the title is the target under its own id
    reviewed = three_headings()
    reviewed[0][1].reviewed = True
    titled = render(reviewed)
    assert "checked-notice" not in titled.split("<body>", 1)[1]
    assert 'href="#p1-e0">Skip' in titled
    assert '<h1 id="p1-e0" tabindex="-1">Motion</h1>' in titled


# ----------------------------------------------------------------------------- contents list


def test_three_headings_make_a_nested_contents_list_of_links_to_their_ids():
    html = render(three_headings())
    nav = contents_nav(html)
    assert nav.startswith('<nav class="toc" aria-label="Contents">')
    # the title stands right above the list and is not an entry of it
    assert (
        '<ul><li><a href="#p1-e2">Speed</a></li><li><a href="#p1-e4">Velocity</a></li></ul>'
    ) in nav
    assert html.count("<nav") == 1
    # after the title, so the title is the first thing on a phone, and closed under 40rem
    assert html.index("skip-link") < html.index("<h1") < html.index("<nav")
    assert '<details class="toc-details"><summary' in nav and "<details open" not in nav
    for target in re.findall(r'href="#([^"]+)"', nav):
        assert f'id="{target}"' in html
    assert all(c.passed for c in static_checks(html) if c.severity == "error")


def test_the_contents_list_text_is_escaped():
    pairs = numbered(
        [heading(0, "Title", 1), heading(1, "<b>One</b> & two", 2), heading(2, "Four", 2)]
    )
    nav = contents_nav(render(pairs))
    assert "<b>" not in nav and "&lt;b&gt;One&lt;/b&gt; &amp; two" in nav


# ----------------------------------------------------------------------------- page markers


def two_pages() -> list[Element | tuple[Element, Fix]]:
    return numbered(
        [
            block(0, Kind.PARAGRAPH, "First page."),
            block(1, Kind.PARAGRAPH, "Second page, first block.", page=1),
            block(2, Kind.PARAGRAPH, "Second page, second block.", page=1),
            block(0, Kind.PARAGRAPH, "Third page.", page=2),
        ]
    )


def questions_over_a_break() -> list[Element | tuple[Element, Fix]]:
    """Numbered questions with lettered parts: question 2 and its parts are on page 2."""

    def item(index: int, marker: str, text: str, level: int, page: int) -> Element:
        return block(
            index,
            Kind.LIST_ITEM,
            text,
            page=page,
            list_marker=marker,
            list_ordered=True,
            list_level=level,
        )

    return numbered(
        [
            block(0, Kind.PARAGRAPH, "Answer every question."),
            item(1, "1.", "Name a producer.", 1, 0),
            item(2, "(a)", "In a pond.", 2, 0),
            item(3, "(b)", "In a forest.", 2, 0),
            item(4, "2.", "Name a consumer.", 1, 1),
            item(5, "(a)", "In a desert.", 2, 1),
            item(6, "(b)", "In the sea.", 2, 1),
        ]
    )


@pytest.mark.parametrize("pairs", [two_pages(), questions_over_a_break()], ids=["blocks", "lists"])
def test_a_marker_precedes_the_first_block_of_each_page_by_its_pdf_position(pairs):
    """One marker per page, in page order, between the last block of a page and the first of
    the next: a nested list asks for its items' markers in reading order too."""
    html = render(pairs)
    markers = re.findall(
        r'<hr role="doc-pagebreak" aria-label="(Page \d+)"(?: id="([^"]*)")?>', html
    )
    elements = [p[0] if isinstance(p, tuple) else p for p in pairs]
    pages = sorted({e.page for e in elements})
    assert markers == [(f"Page {p + 1}", f"pagebreak-{p + 1}") for p in pages]
    for element in elements:
        at = html.index(element.text or "")
        assert html.index(f"pagebreak-{element.page + 1}") < at
        if element.page + 1 in pages:
            assert at < html.index(f"pagebreak-{element.page + 2}")


# ----------------------------------------------------------------------------- footnotes


def noted(*, with_link: bool = True) -> tuple[list[Element | tuple[Element, Fix]], list[str]]:
    text = "Light travels fast.1 It is a constant."
    links = [Link(start=19, end=20, kind="internal", target_id="p1-e1")] if with_link else []
    pairs = numbered(
        [
            block(0, Kind.PARAGRAPH, text, links=links),
            block(1, Kind.PARAGRAPH, "1 In a vacuum."),
        ]
    )
    return pairs, ["p1-e1"]


def test_the_mark_is_a_noteref_the_note_a_footnote_and_the_note_links_back():
    pairs, ids = noted()
    html = render(pairs, footnote_ids=ids)
    assert '<a href="#p1-e1" id="noteref-p1-e1" role="doc-noteref">1</a>' in html
    assert '<div role="doc-footnote" id="p1-e1"><p>1 In a vacuum. ' in html
    assert (
        '<a class="backlink readablestem" href="#noteref-p1-e1" role="doc-backlink">'
        "Back to the text</a></p></div>"
    ) in html
    ids_used = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids_used) == len(set(ids_used))
    assert all(c.passed for c in static_checks(html) if c.severity == "error")


def test_a_link_to_a_part_left_out_of_the_document_is_plain_words_wherever_it_stands():
    # a paragraph, a figure's caption, a table's caption and a table's cell of a Word or LaTeX
    # source, each linking to p9-e9, a part the instructor left out
    gone = [Link(start=4, end=9, kind="internal", target_id="p9-e9")]
    grid = TableGrid(
        rows=1, cols=1, caption="See there.", caption_links=gone,
        cells=[TableCell(row=0, col=0, text="See there.", links=gone)],
    )  # fmt: skip
    table = block(2, Kind.TABLE, "")
    fix = Fix(
        element_id=table.id, kind=Kind.TABLE, status=Status.ACCEPTED, table=TableFix(grid=grid)
    )
    pairs: list[Element | tuple[Element, Fix]] = [
        block(0, Kind.PARAGRAPH, "See there.", links=gone),
        block(1, Kind.FIGURE, "", caption="See there.", caption_links=gone),
        (table, fix),
    ]
    html = render(pairs)
    assert html.count("See there.") >= 4
    assert "p9-e9" not in html


# ----------------------------------------------------------------------------- axe


@pytest.mark.browser
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_finds_no_problems_with_the_navigation_in_either_scheme(scheme):
    pytest.importorskip("playwright.sync_api")
    deeper = numbered(
        [
            heading(0, "Motion", 1),
            heading(1, "Speed", 2, page=1),
            block(2, Kind.PARAGRAPH, "Light travels fast.1 It is a constant.", page=1,
                  links=[Link(start=19, end=20, kind="internal", target_id="p2-e3")]),
            block(3, Kind.PARAGRAPH, "1 In a vacuum.", page=1),
            heading(4, "Velocity", 2, page=2),
        ]
    )  # fmt: skip
    html = render(deeper, footnote_ids=["p2-e3"], page_labels={0: "iv", 1: "1", 2: "2"})
    checks = axe_checks(html, color_scheme=scheme)  # type: ignore[arg-type]
    if [c.code for c in checks] == ["skipped"]:
        pytest.skip("Chromium for Playwright is not installed")
    assert [c for c in checks if not c.passed] == []
    assert "doc-footnote" in html and "doc-noteref" in html


@pytest.mark.browser
def test_on_a_phone_the_title_is_on_the_first_screen_and_the_skip_link_lands_on_its_target():
    """F-116: a long Contents list no longer hides the title on a 390 px screen. It is a closed
    line there, a control that works from the keyboard, and an open list from 40rem up. The
    skip link lands on the notice a reader must not miss (this page is not reviewed), which
    stands right above the title."""
    sync_api = pytest.importorskip("playwright.sync_api")
    pairs = [heading(0, "Motion", 1)]
    for n in range(20):
        pairs += [heading(2 * n + 1, f"Section {n}", 2), block(2 * n + 2, Kind.PARAGRAPH, "Text.")]
    html = render(numbered(pairs))
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except sync_api.Error:
            pytest.skip("Playwright's Chromium is not installed")
        try:
            page = browser.new_page(viewport={"width": 390, "height": 700})
            page.set_content(html)
            title_bottom = page.evaluate(
                "document.querySelector('h1').getBoundingClientRect().bottom"
            )
            was_open = page.evaluate("document.querySelector('.toc-details').open")
            page.keyboard.press("Tab")
            page.keyboard.press("Enter")  # the skip link
            landed = page.evaluate(
                "'#' + document.activeElement.id === "
                "document.querySelector('.skip-link').getAttribute('href')"
            )
            page.focus(".toc-details > summary")
            page.keyboard.press("Enter")  # the contents line, from the keyboard
            opened = page.evaluate("document.querySelector('.toc-details').open")
            page.set_viewport_size({"width": 1000, "height": 700})
            controls = page.evaluate(
                "getComputedStyle(document.querySelector('.toc-details > summary')).display"
            )
            first_link = page.evaluate(
                "document.querySelector('.toc a').getBoundingClientRect().height"
            )
        finally:
            browser.close()
    assert title_bottom < 700 and not was_open and landed and opened
    assert controls == "none" and first_link > 0  # from 40rem up the list is shown, with no control

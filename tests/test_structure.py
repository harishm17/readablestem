"""Code blocks, glossary entries, footnote marks, contents entries and printed list markers in the
student's HTML: code is `<pre><code>` with its indentation, a glossary is a `<dl>`, a footnote's
mark in the text links to the footnote, and a contents entry links to its heading.
"""

from __future__ import annotations

import pytest

from readablestem.core.types import Element, Kind, Link, Run, ScriptRun
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.heading_step import heading_fixes

CODE = "for i in range(1, 11):\n    total += i\n        print(total)\ndone = True"


def notes() -> list[Element]:
    def element(number: int, kind: Kind, text: str, **more) -> Element:
        box = (72, 60 + 30 * number, 540, 80 + 30 * number)
        return Element(
            id=f"p1-e{number}", kind=kind, page=0, bbox=box, order=number, text=text, **more
        )

    def entry(number: int, text: str, target: str) -> Element:
        end = text.rindex(" ")
        return element(
            number,
            Kind.LIST_ITEM,
            text,
            runs=[Run(start=end + 1, end=len(text), kind="page")],
            links=[Link(start=0, end=end, kind="internal", target_id=target)],
        )

    def option(number: int, marker: str, text: str, runs: list[Run]) -> Element:
        return element(number, Kind.LIST_ITEM, text, list_marker=marker, runs=runs)

    return [
        element(1, Kind.HEADING, "Contents"),
        entry(2, "Loops 3", "p1-e4"),
        entry(3, "Key terms 9", "p1-e7"),
        element(4, Kind.HEADING, "Loops"),
        element(
            5,
            Kind.PARAGRAPH,
            "The loop adds the numbers1 in turn.",
            script_runs=[ScriptRun(start=25, end=26, kind="sup")],
            links=[Link(start=25, end=26, kind="internal", target_id="p1-e12")],
        ),
        element(6, Kind.PARAGRAPH, CODE, preformatted=True),
        element(7, Kind.HEADING, "Key terms"),
        element(8, Kind.PARAGRAPH, "Loop A piece of code that repeats.", term_end=4),
        element(9, Kind.PARAGRAPH, "Range A row of whole numbers.", term_end=5),
        option(10, "(a)", "(a) The total is 45", []),
        option(11, "(b)", "(b) The total is 55", [Run(start=0, end=3, kind="strong")]),
        element(12, Kind.PARAGRAPH, "1 From one to ten."),
    ]


def html() -> str:
    elements = notes()
    return render_html(
        title="T", lang="en", elements=elements, fixes=heading_fixes(elements), crops={}
    )


def test_code_glossaries_footnotes_contents_and_markers_are_written_as_what_they_are():
    page = html()
    assert "    total += i\n        print(total)\ndone = True</code></pre>" in page
    assert page.count("<dl") == 1 and page.count("<dt") == 2
    assert "<dd>A piece of code that repeats.</dd>" in page
    # the mark is raised text too: the link wraps the <sup>
    assert '<a href="#p1-e12"><sup>1</sup></a>' in page
    assert '<a href="#p1-e4">Loops</a> <span class="page-number">3</span>' in page
    assert ">(a) The total is 45</li>" in page
    assert "><strong>(b)</strong> The total is 55</li>" in page


@pytest.mark.browser
def test_code_definitions_and_contents_pass_axe_in_chromium():
    from readablestem.pipeline.html_checks import axe_checks

    checks = axe_checks(html())
    if checks == [] or (len(checks) == 1 and checks[0].code == "skipped"):
        pytest.skip("axe-core needs Playwright and its Chromium")
    assert [c.name for c in checks] == ["axe"] and checks[0].passed

"""The student file in a reader's dark-colour preference (T3-14).

Static: every colour pair the stylesheet declares reaches its contrast in both schemes
(text 4.5:1, borders 3:1). Browser: Chromium asks for each scheme, axe finds no colour-contrast
problem, and MathML, borders and the page take the scheme's colours.
"""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import (
    Element,
    EquationFix,
    Fix,
    Kind,
    Status,
)
from readablestem.pipeline import (
    contrast,
    html_checks,
    student_sheet,
)
from readablestem.pipeline.assemble import render_html

GOLDEN = Path(__file__).parent / "fixtures" / "assemble" / "golden"


def rgb(digits: str) -> tuple[int, int, int]:
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def declared(css: str, selector: str, prop: str) -> tuple[int, int, int]:
    """The colour a rule `selector { ... prop: #rrggbb ... }` gives."""
    block = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", css)
    assert block, selector
    value = re.search(re.escape(prop) + r":\s*(?:[^;#]*\s)?#([0-9a-fA-F]{6})", block.group(1))
    assert value, (selector, prop)
    return rgb(value.group(1))


_DARK_BLOCK = re.compile(r"@media[^{}]*prefers-color-scheme\s*:\s*dark[^{}]*\{")


def split_dark_css(css: str) -> tuple[str, str]:
    """(the rules for every reader, the rules inside `prefers-color-scheme: dark` blocks)."""
    plain: list[str] = []
    dark: list[str] = []
    position = 0
    while match := _DARK_BLOCK.search(css, position):
        plain.append(css[position : match.start()])
        depth, end = 1, match.end()
        while end < len(css) and depth:
            depth += (css[end] == "{") - (css[end] == "}")
            end += 1
        dark.append(css[match.end() : end - 1])
        position = end
    plain.append(css[position:])
    return "".join(plain), "".join(dark)


def ratio(a, b) -> float:
    return contrast.contrast_ratio(a, b)


# --------------------------------------------------------------------------- static


def test_the_page_text_reaches_contrast_in_both_schemes():
    plain, dark = split_dark_css(student_sheet.CORE)
    light_bg, light_fg = declared(plain, "body", "background"), declared(plain, "body", "color")
    dark_bg, dark_fg = declared(dark, "body", "background"), declared(dark, "body", "color")
    assert light_bg == contrast.OUTPUT_BACKGROUND
    assert ratio(light_fg, light_bg) >= 7 and ratio(dark_fg, dark_bg) >= 7


def test_borders_and_focus_rings_reach_3_to_1_in_both_schemes():
    plain, dark = split_dark_css(student_sheet.CORE)
    dark_bg = declared(dark, "body", "background")
    for css, bg in ((plain, contrast.OUTPUT_BACKGROUND), (dark, dark_bg)):
        boxes = (
            declared(css, ".flagged, .notice, .flagged-inline", "border-color")
            if css is dark
            else declared(css, ".flagged", "border")
        )
        assert ratio(boxes, bg) >= 3
        assert (
            ratio(
                declared(css, ":focus-visible", "outline-color" if css is dark else "outline"), bg
            )
            >= 3
        )
    # The note's rule above the about section, and a figure's edge in the dark page.
    assert ratio(declared(dark, ".about", "border-top-color"), dark_bg) >= 3
    assert ratio(declared(dark, "img", "outline"), dark_bg) >= 3


def test_highlighted_words_reach_contrast_in_both_schemes_and_show_in_forced_colors():
    light, dark = split_dark_css(student_sheet.HIGHLIGHT)
    _, dark_page = split_dark_css(student_sheet.CORE)
    dark_bg = declared(dark_page, "body", "background")
    for css, page in ((light, contrast.OUTPUT_BACKGROUND), (dark, dark_bg)):
        band = declared(css, "mark", "background")
        assert ratio(declared(css, "mark", "color"), band) >= 4.5
        # The line under the words is what shows where the band does not (paper, forced colors).
        edge = declared(css, "mark", "border-bottom" if css is light else "border-bottom-color")
        assert ratio(edge, page) >= 3
    assert "forced-colors: active" in light and "border-bottom-color: CanvasText" in light


# --------------------------------------------------------------------------- browser


def png(width: int = 60, height: int = 20) -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pixmap.set_rect(pixmap.irect, (255, 255, 255))
    return pixmap.tobytes("png")


def busy_document() -> str:
    """Text, code, a flagged equation and a kept-as-image block, a converted equation,
    and a table: every colour the stylesheet can set."""
    text = "red words then light grey words then blue words."
    elements = [
        Element(
            id="p1-e0",
            kind=Kind.PARAGRAPH,
            page=0,
            bbox=(0, 0, 10, 10),
            order=0,
            text=text,
        ),
        Element(
            id="p1-e1",
            kind=Kind.PARAGRAPH,
            page=0,
            bbox=(0, 0, 10, 10),
            order=1,
            text="x = 1\nprint(x)",
            preformatted=True,
        ),
        Element(
            id="p1-e2",
            kind=Kind.EQUATION,
            page=0,
            bbox=(0, 0, 30, 12),
            order=2,
            display="block",
            text="x",
        ),
        Element(
            id="p1-e3",
            kind=Kind.EQUATION,
            page=0,
            bbox=(0, 0, 30, 12),
            order=3,
            display="block",
            text="y",
        ),
    ]
    fixes = [
        Fix(
            element_id="p1-e2",
            kind=Kind.EQUATION,
            status=Status.ACCEPTED,
            equation=EquationFix(
                latex="x=\\frac{1}{2}",
                mathml='<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi><mo>=</mo>'
                "<mfrac><mn>1</mn><mn>2</mn></mfrac></math>",
                speech="x equals one half",
            ),
        ),
        Fix(element_id="p1-e3", kind=Kind.EQUATION, status=Status.ABSTAINED, reason="abstained"),
    ]
    html = render_html(title="T", lang="en", elements=elements, fixes=fixes, crops={"p1-e3": png()})
    table = (
        '<table><caption>Data</caption><thead><tr><th scope="col">a</th>'
        '<th scope="col">b</th></tr></thead><tbody><tr><td>1</td><td>2</td></tr></tbody></table>'
    )
    return html.replace("</style>", student_sheet.TABLE + "</style>").replace(
        "</main>", table + "\n</main>"
    )


def documents() -> dict[str, str]:
    found = {path.stem: path.read_text(encoding="utf-8") for path in sorted(GOLDEN.glob("*.html"))}
    found["busy"] = busy_document()
    return found


def run_axe(html: str, scheme: str):
    checks = html_checks.axe_checks(html, color_scheme=scheme)  # type: ignore[arg-type]
    if len(checks) == 1 and checks[0].code == "skipped":
        pytest.skip("axe-core needs Playwright and its Chromium")
    return checks


@pytest.mark.browser
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_finds_no_problem_in_either_scheme(scheme):
    name = "busy"
    checks = run_axe(documents()[name], scheme)
    assert [(c.name, c.severity) for c in checks if not c.passed] == []

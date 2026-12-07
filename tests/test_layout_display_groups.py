"""Display equations that one printed line or one printed equation is cut into (2026-11-03).

Found on the development papers (docs/eval-dev-baseline-2026-11-03.md, "Display grouping"):

- two formulas set on one line with a word between them ("P_A = ... and P_B = ...", "0 < p < 1
  for all i") came out as two or three elements, with the word left in the paragraph after both;
- the right half of a long aligned row, a bare fraction with no main row to chain it to,
  opened an equation of its own, and a row that starts with "=" joined that one instead of the
  display above;
- a trailing ellipsis ("j = 1, 2, 3, ...", "0 > s_1 > s_2 > ...") was trimmed off an inline
  formula as if it were the full stop.

`tests/fixtures/layout/latex/display_groups.tex` is the TeX source of the PDF the first and last
are checked on (rebuild with `make_pdfs.py`).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from readablestem.core.types import Element, Kind
from readablestem.pipeline.layout import analyze

PDF = Path(__file__).parent / "fixtures" / "layout" / "latex" / "display_groups.pdf"


def nospace(text: str | None) -> str:
    return "".join((text or "").split())


@pytest.fixture(scope="module")
def elements() -> list[Element]:
    return analyze(PDF.read_bytes(), display_grouping=True).elements


def blocks(elements: list[Element]) -> list[Element]:
    return [e for e in elements if e.kind == Kind.EQUATION and e.display == "block"]


def inline(elements: list[Element]) -> list[str]:
    return [nospace(e.text) for e in elements if e.kind == Kind.EQUATION and e.display != "block"]


# ------------------------------------------------------------ two formulas and a word


def test_two_fractions_with_and_between_them_are_one_display_with_one_number(elements):
    (found,) = [e for e in blocks(elements) if "PA" in nospace(e.text)]
    text = nospace(found.text)
    assert (
        "and" in text and "PB" in text and text.index("PA") < text.index("and") < text.index("PB")
    )
    assert found.equation_label == "(1)"
    # the word is part of the display, not a paragraph left after it
    assert not [e for e in elements if e.kind == Kind.PARAGRAPH and nospace(e.text) == "and"]


# ------------------------------------------------------------ the right half of a long row


def fraction(page, x: float, axis: float, top: str, bottom: str, width: float, size=9.0):
    page.insert_text((x, axis - 2.5), top, fontsize=size)
    page.draw_line((x - 2, axis), (x + width, axis), width=0.6)
    page.insert_text((x, axis + size), bottom, fontsize=size)

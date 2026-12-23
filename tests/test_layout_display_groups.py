"""Display equations that one printed line or one printed equation is cut into (2026-11-03).

Found on the development papers:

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
    return analyze(PDF.read_bytes()).elements


def blocks(elements: list[Element]) -> list[Element]:
    return [e for e in elements if e.kind == Kind.EQUATION and e.display == "block"]


def inline(elements: list[Element]) -> list[str]:
    return [nospace(e.text) for e in elements if e.kind == Kind.EQUATION and e.display != "block"]


# ------------------------------------------------------------ the right half of a long row


def fraction(page, x: float, axis: float, top: str, bottom: str, width: float, size=9.0):
    page.insert_text((x, axis - 2.5), top, fontsize=size)
    page.draw_line((x - 2, axis), (x + width, axis), width=0.6)
    page.insert_text((x, axis + size), bottom, fontsize=size)

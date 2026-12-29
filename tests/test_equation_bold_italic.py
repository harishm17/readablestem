"""`\\bm`, `\\boldsymbol` and `\\mathbf` look alike in a crop and every reading says `\\mathbf`.

The real-world development set has 62 equations in three papers (CMMIB fonts) where the author's
`\\bm x_t` was read as `\\mathbf{x}_t`, 2.6% of its gold. The face is in the PDF's font name."""

from __future__ import annotations

from readablestem.pipeline.equation_step import restyle_bold_italic

B_Y = "\U0001d432"  # MATHEMATICAL BOLD SMALL Y


def test_mathbf_stays_for_an_upright_bold_letter_or_without_evidence():
    assert restyle_bold_italic(r"\mathbf{y}", f"{B_Y}") == r"\mathbf{y}"
    assert restyle_bold_italic(r"\mathbf{x}", "x") == r"\mathbf{x}"
    assert restyle_bold_italic(r"\mathbf{x}", None) == r"\mathbf{x}"

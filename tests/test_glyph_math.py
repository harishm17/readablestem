"""Where an inline formula starts and ends, from the glyphs (`pipeline/glyph_math.py`, T11).

The rules are pure functions of a row's characters, tested here on hand-made rows; the
layout-level tests build small PDFs of a pdfTeX producer with the base-14 fonts, so no real
document is needed. Cases come from the real-world development set
(docs/eval-equation-diagnostics.md, "Inline span edges"): `\\rho_{m,q}(x)` read as `q(x)`,
`\\mathcal O(\\sqrt T)` as `O(\\sqrt`, `\\Delta t = 24` read with its `h`, `\\phi = 5\\%` cut short,
`\\operatorname{supp}(X)` as `X`.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf

from readablestem.core.types import Element, Kind
from readablestem.pipeline import glyph_math
from readablestem.pipeline.layout import analyze


@dataclass
class G:
    """A glyph as `glyph_math` reads it."""

    c: str
    x0: float = 0.0
    x1: float = 0.0
    size: float = 10.0

    @property
    def blank(self) -> bool:
        return self.c.isspace()


def row(text: str, width: float = 5.0, gaps: dict[int, float] | None = None) -> list[G]:
    """Glyphs of `text` side by side; `gaps[i]` is the space before glyph i."""
    out, x = [], 0.0
    for i, ch in enumerate(text):
        x += (gaps or {}).get(i, 0.0)
        w = 0.0 if ch.isspace() else width
        out.append(G(ch, x, x + w))
        x += w
    return out


# ------------------------------------------------------------------ the rules


def test_a_comma_at_the_baseline_or_at_the_end_of_an_index_is_not():
    chars = row("pm,q")
    assert not glyph_math.script_punctuation(chars, [False, True, False, True], 2)
    assert not glyph_math.script_punctuation(chars, [False, True, True, False], 2)  # index ends
    assert not glyph_math.script_punctuation(row("pm,"), [False, True, True], 2)


# ------------------------------------------------------------------ in the layout

BODY = 11.0


def one_page(fill, producer: str = "pdfTeX-1.40.25") -> bytes:
    doc = pymupdf.open()
    doc.set_metadata({"producer": producer})
    fill(doc.new_page(width=612, height=792))
    return doc.tobytes()


def put(page, x: float, y: float, text: str, font: str, size: float = BODY) -> float:
    page.insert_text((x, y), text, fontsize=size, fontname=font)
    return x + pymupdf.get_text_length(text, fontname=font, fontsize=size)


def equations(elements: list[Element]) -> list[str]:
    return [(e.text or "").replace(" ", "") for e in elements if e.kind == Kind.EQUATION]


def sentence(page, before: str, after: str, parts) -> None:
    """`before`, the formula `parts` ((text, font, size, rise) each), then `after`, on one line."""
    x = put(page, 72, 100, before, "helv")
    for text, font, size, rise in parts:
        x = put(page, x, 100 + rise, text, font, size)
    put(page, x, 100, after, "helv")


def test_a_percent_sign_after_the_number_is_in_the_formula():
    def fill(page):
        sentence(
            page,
            "At a volume fraction ",
            " the sample stays clear throughout the whole run.",
            [("f", "heit", BODY, 0), (" = 5%", "helv", BODY, 0)],
        )

    assert equations(analyze(one_page(fill)).elements) == ["f=5%"]


def test_an_english_word_before_a_bracket_is_not_taken_into_the_formula():
    def fill(page):
        sentence(
            page,
            "Every function",
            " is measured on the page and the other pieces are fine.",
            [("(", "helv", BODY, 0), ("x", "heit", BODY, 0), (")", "helv", BODY, 0)],
        )

    assert all(not t.startswith("function") for t in equations(analyze(one_page(fill)).elements))


def test_the_rules_leave_a_document_not_made_by_tex_alone():
    def fill(page):
        sentence(
            page,
            "The step is ",
            " in every experiment of this series of runs.",
            [("t", "heit", BODY, 0), (" = 24", "helv", BODY, 0), ("h", "helv", BODY, 0)],
        )

    assert equations(analyze(one_page(fill)).elements) == ["t=24"]
    # A browser print sets units inside the maths: its formulas keep the unit.
    assert equations(analyze(one_page(fill, producer="Skia/PDF m120")).elements) == ["t=24h"]

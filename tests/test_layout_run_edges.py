"""Where an inline formula starts and ends.

The author's math mode stops at the dollar sign: the parentheses of "(x = 0.9)", the unit of
"t = 915 s" and the citation of "x = 5 [8]" are the sentence's, not the formula's. On the 25
development papers 27 of the 31 formulas the layout cut inside a pair of parentheses had the
pair outside the author's maths (the 4 others were tuples, "(a, b)"), and of the formulas that
ended in an upright unit 37 were span failures against 2 that were exact. The formula keeps
what is inside; the words stay text. These are a TeX author's conventions: they apply to PDFs
typeset by TeX (`page_type.producer_hint`), not to a Chromium print of MathML.
"""

from __future__ import annotations

import re
import unicodedata

import pymupdf
import pytest

from readablestem.core.types import Element, Kind
from readablestem.pipeline.layout import analyze

BODY = 11.0


def one_page(fill, producer: str = "pdfTeX-1.40.25") -> bytes:
    doc = pymupdf.open()
    doc.set_metadata({"producer": producer})
    fill(doc.new_page(width=612, height=792))
    return doc.tobytes()


def line(page: pymupdf.Page, y: float, *pieces: tuple[str, str], x: float = 72) -> None:
    for text, font in pieces:
        page.insert_text((x, y), text, fontsize=BODY, fontname=font)
        x += pymupdf.get_text_length(text, fontname=font, fontsize=BODY)


def found(sentence: str) -> list[str]:
    def fill(page):
        line(page, 100, (sentence, "helv"))

    elements: list[Element] = analyze(one_page(fill)).elements
    return [e.text or "" for e in elements if e.kind == Kind.EQUATION]


def test_a_list_with_an_ellipsis_is_one_formula():
    assert found(
        "The index runs over i = 1, ..., S in every one of the sums that we write down."
    ) == ["i = 1, ..., S"]


VECTOR_SUM = [("Take ", "helv"), ("A", "hebo"), (" = 2 ", "helv"), ("i", "hebo")]
VECTOR_SUM += [(" + 4 ", "helv"), ("j", "hebo"), (" + 3 ", "helv"), ("k", "hebo")]
VECTOR_SUM += [(" as the vector from the tail to the head.", "helv")]


@pytest.mark.parametrize(
    ("pieces", "formulas"),
    [
        (VECTOR_SUM, ["A = 2 i + 4 j + 3 k"]),
        ([("X = a real number between a and b, in some cases.", "helv")], []),
        ([("Take B = A and a vector A and read its length.", "helv")], ["B = A"]),
    ],
    ids=["bold vector", "article", "capital"],
)
def test_a_letter_at_the_edge_of_a_formula_is_told_from_an_article_and_a_unit(pieces, formulas):
    elements = analyze(one_page(lambda page: line(page, 100, *pieces))).elements
    read = [e.text or "" for e in elements if e.kind == Kind.EQUATION]
    assert [unicodedata.normalize("NFKC", text) for text in read] == formulas


def test_the_signature_of_a_map_is_one_formula():
    def fill(page):
        # Helvetica has no arrow: the CJK font draws it.
        page.insert_font(fontname="arrows", fontbuffer=pymupdf.Font("cjk").buffer)
        x = 72.0
        for text, name, font in (
            ("The map ", "helv", "helv"),
            ("H", "heit", "heit"),
            (" : ", "helv", "helv"),
            ("R", "heit", "heit"),
            (" \u2192 ", "arrows", "cjk"),
            ("S", "heit", "heit"),
            (" is smooth on the whole domain.", "helv", "helv"),
        ):
            page.insert_text((x, 100), text, fontsize=BODY, fontname=name)
            x += pymupdf.Font(font).text_length(text, fontsize=BODY)

    elements: list[Element] = analyze(one_page(fill)).elements
    assert [e.text for e in elements if e.kind == Kind.EQUATION] == ["H : R \u2192 S"]


def typeset(sentence: str, producer: str) -> list[str]:
    """The inline formulas of one line: `_x_` is an italic letter, `~0~` a lowered digit, the
    rest is upright text."""

    def fill(page):
        x = 72.0
        for piece in re.split(r"(_.+?_|~.+?~)", sentence):
            text, font, size, lift = piece, "helv", BODY, 0.0
            if piece[:1] == "_" and piece[-1:] == "_":
                text, font = piece[1:-1], "heit"
            elif piece[:1] == "~" and piece[-1:] == "~":
                text, size, lift = piece[1:-1], 0.7 * BODY, 0.25 * BODY
            page.insert_text((x, 100 + lift), text, fontsize=size, fontname=font)
            x += pymupdf.get_text_length(text, fontname=font, fontsize=size)

    elements: list[Element] = analyze(one_page(fill, producer)).elements
    return [e.text or "" for e in elements if e.kind == Kind.EQUATION]


def test_an_index_with_a_colon_stays_in_its_formula_in_a_converted_file():
    """`dx_{1:T}` of a TeX paper whose producer field was rewritten (no `pdfTeX`): the colon of
    the index is set in Computer Modern, which says TeX set it."""
    from pathlib import Path

    pdf = (Path(__file__).parent.parent / "data/real-tables/2407.13734.pdf").read_bytes()

    elements = analyze(pdf, pages=[0]).elements
    texts = [e.text or "" for e in elements if e.kind == Kind.EQUATION]
    assert any(t.endswith("dx1:T") for t in texts)

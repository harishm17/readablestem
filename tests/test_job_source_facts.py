"""pipeline.source_facts: what the input PDF gives a screen-reader user, as numbers.

PDFs are made here with PyMuPDF: an untagged one with pictures, links, bookmarks, a
title and a bold maths letter, and a tagged one whose structure tree gives some figures
alt text (one through a role map). Facts degrade one by one: a file that cannot be
opened still gets the counts that come from the elements.
"""

from __future__ import annotations

import pytest

from readablestem.pipeline.source_facts import structure_parts

MATH = "http://www.w3.org/1998/Math/MathML"


def math(body: str) -> str:
    return f'<math xmlns="{MATH}" display="block">{body}</math>'


# --------------------------------------------------------------------------- structure


@pytest.mark.parametrize(
    ("body", "parts"),
    [
        ("<mi>x</mi><mo>=</mo><mn>5</mn>", []),
        ("<mfrac><mi>a</mi><mi>b</mi></mfrac>", ["fraction"]),
        ("<msup><mi>λ</mi><mn>2</mn></msup>", ["power"]),
        ("<msup><mi>A</mi><mrow><mo>−</mo><mn>1</mn></mrow></msup>", ["superscript"]),
        ("<msup><mi>f</mi><mo>′</mo></msup>", []),  # a prime reads the same on one line
        ("<msub><mi>v</mi><mn>0</mn></msub>", ["subscript"]),
        ("<msubsup><mi>x</mi><mn>1</mn><mn>2</mn></msubsup>", ["power", "subscript"]),
        ("<msqrt><mi>x</mi></msqrt>", ["root"]),
        ("<munderover><mo>∑</mo><mi>i</mi><mi>n</mi></munderover>", ["limits"]),
        ("<mtable><mtr><mtd><mn>1</mn></mtd></mtr></mtable>", ["rows"]),
        # An aligned derivation: its rows are lines of the text layer, only the fraction
        # inside is lost.
        (
            "<mtable><mtr><mtd><mi>v</mi></mtd><mtd><mo>=</mo></mtd><mtd><mfrac><mi>d</mi>"
            "<mi>t</mi></mfrac></mtd></mtr><mtr><mtd></mtd><mtd><mrow><mo>=</mo></mrow></mtd>"
            "<mtd><mn>2</mn></mtd></mtr></mtable>",
            ["fraction"],
        ),
        (
            "<mtable><mtr><mtd><mi>x</mi></mtd><mtd><mi>x</mi><mo>&gt;</mo><mn>0</mn></mtd>"
            "</mtr></mtable>",
            ["rows"],  # cases: a relation inside a cell, not starting one
        ),
        ("<mover><mi>v</mi><mo>→</mo></mover>", ["accent"]),
        ("<mfrac><msqrt><mi>x</mi></msqrt><mn>2</mn></mfrac>", ["fraction", "root"]),
    ],
)
def test_structure_parts_name_what_one_line_of_text_loses(body, parts):
    assert structure_parts(math(body)) == parts


def test_structure_parts_of_unparseable_or_huge_mathml_are_unknown():
    assert structure_parts("<math><mfrac>") == []
    assert structure_parts("") == []
    assert structure_parts(math("<mfrac><mi>a</mi><mi>b</mi></mfrac>" * 20_000)) == []

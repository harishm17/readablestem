"""Bold and bold-italic Greek letters in output MathML are Unicode mathematical bold letters.

MathML Core, which Chromium implements, draws only `mathvariant="normal"`: `\\boldsymbol{\\omega}`
came out of the converter as `<mi mathvariant="bold-italic">ω</mi>` and was drawn as a plain
omega, so "Use bold omega" in the course notation changed nothing a reader could see. Latin
letters were already written as code points (`\\mathbf{d}` is U+1D41D). The converter's
output and the assembler's sanitiser now do the same for Greek.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from readablestem.core.mathchars import char_variant, styled_char
from readablestem.pipeline.assemble import sanitize_mathml
from readablestem.pipeline.validate import safe_latex_to_mathml


def tokens(mathml: str) -> list[tuple[str, str | None]]:
    root = ET.fromstring(mathml)
    return [
        (el.text or "", el.get("mathvariant"))
        for el in root.iter()
        if el.tag.rpartition("}")[2] in {"mi", "mn", "mo"}
    ]


def test_bold_greek_from_latex_is_a_math_bold_code_point_with_no_attribute():
    ((text, attribute),) = tokens(safe_latex_to_mathml(r"\boldsymbol{\omega}", "inline"))
    assert attribute is None
    assert text == styled_char("\u03c9", "bold-italic") != "\u03c9"
    assert char_variant(text) == "bold-italic"
    assert 0x1D400 <= ord(text) <= 0x1D7FF  # the Mathematical Alphanumeric Symbols block


# ------------------------------------------------------------------- stored MathML


def test_old_stored_bold_greek_is_rewritten_to_a_math_bold_code_point():
    stored = '<math><mi mathvariant="bold">ω</mi></math>'
    shown = sanitize_mathml(stored, display="inline")
    assert shown is not None
    assert styled_char("\u03c9", "bold") in shown
    assert "mathvariant" not in shown

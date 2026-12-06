"""The shape fixes for all maths (`pipeline.mathml_shape`) and the consumers of the shaped
MathML: the product's own speech, the scorers and the HTML writer."""

from __future__ import annotations

import unicodedata
import xml.etree.ElementTree as ET

import pytest

from readablestem.pipeline.speech import mathml_to_speech
from readablestem.pipeline.validate import check_mathml, safe_latex_to_mathml


def convert(latex: str, display: str = "inline") -> str:
    return safe_latex_to_mathml(latex, display)  # type: ignore[arg-type]


def speech(latex: str) -> str:
    return mathml_to_speech(convert(latex))


# ------------------------------------------------------------------------------ the normal form


def _tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _nodes(mathml: str, tag: str) -> list[ET.Element]:
    return [n for n in ET.fromstring(mathml).iter() if _tag(n) == tag]


def _spelled(mathml: str) -> bool:
    return any(len(n.text or "") == 1 for n in _nodes(mathml, "mi") if (n.text or "") in "sinco")


def _prime_is_operator(mathml: str) -> bool:
    primes = [n for n in ET.fromstring(mathml).iter() if (n.text or "") in ("′", "″")]
    return bool(primes) and all(_tag(n) == "mo" for n in primes)


def _styled_digits(mathml: str) -> bool:
    return any(
        n.get("mathvariant")
        or any(unicodedata.name(c, "").startswith("MATHEMATICAL") for c in n.text or "")
        for n in _nodes(mathml, "mn")
    )


def _variant_on_operator(mathml: str) -> bool:
    return any(n.get("mathvariant") for n in _nodes(mathml, "mo"))


def _marked(mathml: str) -> list[bool]:
    return [n.get("data-aligned-rows") == "true" for n in _nodes(mathml, "mtable")]


@pytest.mark.parametrize(
    ("rule", "latex", "clean"),
    [
        ("function name", r"cos \theta + \mathrm{sin} x", lambda m: not _spelled(m)),
        ("digits", r"\mathbf{3.3}\cdot\mathbf{10}^{18}", lambda m: not _styled_digits(m)),
        ("converter attribute", r"\mathbf{0.29\pm0.07}", lambda m: not _variant_on_operator(m)),
        ("prime", r"f'(x) + g^{\prime\prime}", _prime_is_operator),
        (
            "aligned rows",
            r"\begin{aligned} a &= b \\ c &= d \end{aligned}",
            lambda m: _marked(m) == [True],
        ),
        (
            "matrix is not rows",
            r"\begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix}",
            lambda m: _marked(m) == [False],
        ),
    ],
)
def test_the_normal_form_has_one_rule_per_fault(rule: str, latex: str, clean) -> None:  # type: ignore[no-untyped-def]
    assert clean(convert(latex)), rule


def test_a_function_name_is_one_token_and_is_spoken_as_the_function() -> None:
    assert "sine" in speech(r"\mathrm{sin} x") and "s i n" not in speech(r"\mathrm{sin} x")
    assert "cosine theta" in speech(r"cos \theta")
    assert "m a x" not in speech(r"{\rm max}_x f")
    assert "r" in [n.text for n in _nodes(convert(r"\mathrm{ran}"), "mi")]  # not a function: kept
    assert [n.text for n in _nodes(convert(r"Pr = 2"), "mi")] == ["P", "r"]  # the Prandtl number
    assert [n.text for n in _nodes(convert(r"ln = 6"), "mi")] == ["l", "n"]  # may be a product
    assert "natural log" in speech(r"\mathrm{ln} x")


# ----------------------------------------------------------------------------- labelled arrows


def test_a_labelled_arrow_is_an_arrow_with_its_label_and_nothing_around_them() -> None:
    root = ET.fromstring(convert(r"x \xrightarrow{f} y"))
    (over,) = [n for n in root.iter() if n.tag.endswith("mover")]
    assert [c.tag.rsplit("}", 1)[-1] for c in over] == ["mo", "mi"]
    assert not [n for n in root.iter() if n.tag.endswith(("mpadded", "mstyle", "mspace"))]
    assert not [c for c in check_mathml(convert(r"x \xrightarrow{f} y")) if not c.passed]

r"""The MathML shape of chemistry (`pipeline.chem_mathml`) and the one `intent` it writes.

The shape is what MathCAT's chemistry rules recognise (docs/chemistry.md, "MathML shape"); the
tests with the real engines are in `tests/test_screenreader_shape.py`. Here: the tree, what is
left alone, and the allowlists that accept `intent` for exactly two values.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from readablestem.core import mathml_intent
from readablestem.pipeline import safe_html, validate
from readablestem.pipeline.chem import ce_to_latex
from readablestem.pipeline.validate import check_mathml, safe_latex_to_mathml
from readablestem.web import mathml as web_mathml

NS = "{http://www.w3.org/1998/Math/MathML}"


def convert(latex: str) -> str:
    return safe_latex_to_mathml(latex, "inline")


def tree(latex: str) -> ET.Element:
    return ET.fromstring(convert(latex))


def ce(source: str) -> ET.Element:
    return tree(ce_to_latex(source))


def local(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def words(node: ET.Element) -> list[str]:
    """The text of each token, in order."""
    return ["".join(n.itertext()) for n in node.iter() if len(n) == 0 and local(n) != "mprescripts"]


def intent_of(root: ET.Element) -> str | None:
    found = {n.get("intent") for n in root.iter() if n.get("intent")}
    assert len(found) <= 1
    return found.pop() if found else None


# ------------------------------------------------------------------------------- the shape


def test_water_is_one_mi_per_symbol_with_the_count_on_its_symbol() -> None:
    root = ce("H2O")
    (msub,) = [n for n in root.iter() if local(n) == "msub"]
    assert local(msub[0]) == "mi" and msub[0].get("mathvariant") is None
    assert words(msub) == ["H", "2"]
    tokens = [(local(n), "".join(n.itertext())) for n in root.iter() if len(n) == 0]
    assert tokens == [("mi", "H"), ("mn", "2"), ("mi", "O")]
    assert not [n for n in root.iter() if local(n) == "mtext"]


def test_an_ion_has_its_charge_on_the_last_symbol() -> None:
    root = ce("SO4^2-")
    (msubsup,) = [n for n in root.iter() if local(n) == "msubsup"]
    assert words(msubsup)[:2] == ["O", "4"]
    assert "".join(msubsup[2].itertext()) == "2−"
    assert words(root)[0] == "S"  # the sulfur stays outside the scripts
    (msup,) = [n for n in ce("Na+").iter() if local(n) == "msup"]
    assert words(msup) == ["Na", "+"]


@pytest.mark.parametrize("state", ["aq", "g"])
def test_a_state_is_a_paren_a_symbol_and_a_paren(state: str) -> None:
    root = ce(f"NaCl({state})")
    kids = list(root.find(f"{NS}mrow") if root.find(f"{NS}mrow") is not None else root)
    texts = ["".join(k.itertext()) for k in kids]
    assert texts[-3:] == ["(", state, ")"]
    assert [local(k) for k in kids[-3:]] == ["mo", "mi", "mo"]


def test_a_nuclide_is_mmultiscripts_with_the_numbers_in_front() -> None:
    root = ce("^{14}_{6}C")
    (multi,) = [n for n in root.iter() if local(n) == "mmultiscripts"]
    assert [local(k) for k in multi] == ["mi", "mprescripts", "mn", "mn"]
    assert [k.text for k in multi if local(k) in {"mi", "mn"}] == ["C", "6", "14"]
    assert not [n for n in root.iter() if local(n) == "msubsup"]


def test_the_shaped_output_passes_the_mathml_check_and_is_stable() -> None:
    for source in ("2 H2 + O2 -> 2 H2O", "Na+(aq) + Cl-(aq) <=> NaCl(s)", "^{14}_{6}C", "SO4^2-"):
        mathml = convert(ce_to_latex(source))
        assert not [c for c in check_mathml(mathml) if not c.passed], source
        again = ET.fromstring(mathml)
        from readablestem.pipeline.chem_mathml import shape_chemistry

        shape_chemistry(again)  # a second pass changes nothing
        assert [("".join(n.itertext()), n.get("intent")) for n in again.iter()] == [
            ("".join(n.itertext()), n.get("intent")) for n in ET.fromstring(mathml).iter()
        ], source


# ---------------------------------------------------------------------------- what is left alone


@pytest.mark.parametrize(
    "latex",
    [
        r"x^2 + y^2 = 1",
        r"\text{rate} = k",
    ],
)
def test_maths_without_chemistry_in_it_is_not_reshaped(latex: str) -> None:
    root = tree(latex)
    assert intent_of(root) is None
    assert not [n for n in root.iter() if local(n) == "mmultiscripts"]
    assert not any(
        local(n) == "mi" and n.get("mathvariant") == "normal" and len(n.text or "") == 2
        for n in root.iter()
    )


# ----------------------------------------------------------------------------------- intent


@pytest.mark.parametrize(
    ("source", "intent"),
    [
        ("H2O", ":chemical-formula"),
        ("Fe^3+ + e- -> Fe^2+", ":chemical-equation"),
    ],
)
def test_a_formula_or_a_reaction_on_its_own_carries_the_intent(source: str, intent: str) -> None:
    root = ce(source)
    assert intent_of(root) == intent
    assert root.get("intent") == intent  # on the `math` element, where MathCAT reads it


@pytest.mark.parametrize(
    "spellings",
    [
        (
            r"\mathrm{H_2O}",
            r"\mathrm{H}_2\mathrm{O}",
            r"\mathrm{H}_{2}\mathrm{O}",
            r"\text{H}_2\text{O}",
        ),
        (r"\mathrm{Na^+}", r"\mathrm{Na}^{+}"),
        (r"\mathrm{SO_4^{2-}}", r"\mathrm{SO}_4^{2-}", r"\mathrm{SO_4}^{2-}"),
        (r"\mathrm{CO_2}", r"\mathrm{CO}_2", r"\mathrm{CO}_{2}"),
        (r"{}^{4}_{2}\text{He}", r"{}^{4}_{2}\mathrm{He}"),
        (
            r"\mathrm{2H_2 + O_2 \to 2H_2O}",
            r"2\mathrm{H}_2 + \mathrm{O}_2 \to 2\mathrm{H}_2\mathrm{O}",
        ),
    ],
)
def test_every_spelling_of_a_formula_is_the_same_formula(spellings: tuple[str, ...]) -> None:
    # A reader that follows `intent` heard `\mathrm{H}_2\mathrm{O}` as letters and
    # `\mathrm{H_2O}` as water: the braces round each letter hid the symbol.
    first, *rest = [convert(latex) for latex in spellings]
    assert intent_of(ET.fromstring(first)) in mathml_intent.ALLOWED_INTENTS
    assert rest == [first] * len(rest)


@pytest.mark.parametrize(
    "latex",
    [
        r"\text{rate} = k[\text{NO}_2]^m",
        r"\mathrm{P}_{\mathrm{H_2}}",  # a formula below a letter names what it is of
    ],
)
def test_chemistry_beside_other_maths_gets_no_intent(latex: str) -> None:
    assert intent_of(tree(latex)) is None


# --------------------------------------------------------------------- the allowlists (security)


def with_intent(value: str) -> str:
    return f'<math xmlns="http://www.w3.org/1998/Math/MathML" intent="{value}"><mi>x</mi></math>'


def codes(mathml: str) -> list[str]:
    return [c.code for c in check_mathml(mathml) if not c.passed and c.code]


@pytest.mark.parametrize("value", sorted(mathml_intent.ALLOWED_INTENTS))
def test_the_check_accepts_the_two_chemistry_values(value: str) -> None:
    assert codes(with_intent(value)) == []
    root = validate._parse_xml(with_intent(value))
    assert validate.serialize_mathml(root).count(f'intent="{value}"') == 1


@pytest.mark.parametrize(
    "value",
    [
        ":literal",
        ":chemical-equation:chemical-formula",
        ":unit",  # written by the page from its own reading, never taken from input
        "sun",
    ],
)
def test_any_other_intent_is_refused_everywhere(value: str) -> None:
    mathml = with_intent(value)
    # 1. the MathML check and the serialiser (what safe_latex_to_mathml ends in)
    assert "unsafe_attribute" in codes(mathml)
    with pytest.raises(validate.UnsafeMathMLError):
        validate.serialize_mathml(validate._parse_xml(mathml))
    # 2. the HTML writer drops the attribute
    out = safe_html.sanitize_mathml(mathml, display="inline")
    assert out is not None and "intent" not in out
    # 3. the review screen's sanitiser drops it too
    shown = web_mathml.sanitize_mathml(mathml)
    assert "intent" not in str(shown)


def test_the_two_values_survive_the_html_writer_and_the_review_sanitiser() -> None:
    mathml = convert(ce_to_latex("H2O"))
    html = safe_html.sanitize_mathml(mathml, display="inline")
    assert html is not None and 'intent=":chemical-formula"' in html
    shown = str(web_mathml.sanitize_mathml(mathml))
    assert 'intent=":chemical-formula"' in shown


def test_a_hostile_nesting_is_refused_by_the_converter_not_by_the_interpreter() -> None:
    """The shaping walks the tree; deep input must end in the converter's own refusal."""
    for depth in (300, 900):
        latex = "{" * depth + ce_to_latex("H2O") + "}" * depth
        with pytest.raises(validate.LatexConversionError):
            safe_latex_to_mathml(latex, "inline")
    assert not [
        c for c in check_mathml(convert("{" * 30 + ce_to_latex("H2O") + "}" * 30)) if not c.passed
    ]


# ------------------------------------------------------- words and units are not chemistry

NOT_CHEMISTRY = [
    r"\text{ON} \to \text{OFF}",
    r"\text{HIV}",
    r"\text{CPU} + \text{GPU}",
    r"\mathit{Na} + \mathit{No}",
    r"\text{start} \to \text{end}",
    # upright letters with a script are constants and labels, not boron or hydrogen
    r"\mathrm{d}x",
    r"x_\mathrm{max}",
    r"E_\mathrm{k}",
    r"\mathrm{B}_0",
    r"\mathrm{H_0}",
    r"\mathrm{K}_5",  # a graph
    r"\mathrm{K}_5 \to \mathrm{K}_4",
    r"\mathrm{Re}_2",  # a Reynolds number
    r"5\mathrm{N}",  # newtons
]


def test_a_chemical_formula_carries_its_intent_and_no_upright_style() -> None:
    mathml = convert(ce_to_latex("2 H2 + O2 -> 2 H2O"))
    assert 'intent=":chemical-equation"' in mathml
    assert "mathvariant" not in mathml  # a screen reader would say "normal H"


@pytest.mark.parametrize("latex", NOT_CHEMISTRY)
def test_words_acronyms_and_units_are_converted_as_before(latex: str, monkeypatch) -> None:
    after = convert(latex)
    monkeypatch.setattr(validate, "shape_chemistry", lambda root, **_: False)
    assert after == convert(latex)
    assert "intent" not in after

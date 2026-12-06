r"""`\ce{...}` (mhchem) turned into plain LaTeX for the strict converter (`pipeline.chem`),
the bracket-script grouping, and the MathML a converted species ends up as."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from readablestem.core.latex_groups import group_delimited_scripts
from readablestem.pipeline.chem import CeError, ce_to_latex, convert_ce_commands
from readablestem.pipeline.validate import check_latex, has_errors, safe_latex_to_mathml

NS = "{http://www.w3.org/1998/Math/MathML}"


@pytest.mark.parametrize(
    ("ce", "latex"),
    [
        # formulas
        ("H2O", r"\text{H}_2\text{O}"),
        ("Fe+++", r"\text{Fe}^{3+}"),
        ("1/2 O2", r"\frac{1}{2} \text{O}_2"),
        ("H2O v + CO2 ^", r"\text{H}_2\text{O}\downarrow + \text{CO}_2\uparrow"),
        ("-C#N", r"\text{-}\text{C}\equiv \text{N}"),  # a group's free bond, as a nitrile is drawn
        # a state symbol after a space belongs to the species before it
        (r"H2PO4- (aq) + OH-(aq)", r"\text{H}_2\text{PO}_4^-\text{(aq)} + \text{OH}^-\text{(aq)}"),
    ],
)
def test_ce_subset(ce, latex):
    if latex is None:
        with pytest.raises(CeError):
            ce_to_latex(ce)
        return
    assert ce_to_latex(ce) == latex
    # What comes out passes the allowlist and converts.
    assert not has_errors(check_latex(latex))
    safe_latex_to_mathml(latex, "inline")


@pytest.mark.parametrize(
    "ce",
    [
        "",
        "=-C",  # a bond after a bond
        "Zn(aq, 0.1 M, 25 C)",  # two conditions
        "Ni^{a b*}",
    ],
)
def test_ce_outside_the_subset_is_refused(ce):
    with pytest.raises(CeError):
        ce_to_latex(ce)


def test_convert_ce_commands_in_a_longer_expression():
    assert (
        convert_ce_commands(r"K = \frac{[\ce{NH3}]^2}{[\ce{N2}][\ce{H2}]^3}")
        == r"K = \frac{[\text{NH}_3]^2}{[\text{N}_2][\text{H}_2]^3}"
    )
    assert convert_ce_commands(r"x + 1") == r"x + 1"
    assert convert_ce_commands(r"\ce{H2O}\ce{Na+}") == r"\text{H}_2\text{O}\text{Na}^+"
    assert convert_ce_commands(r"\ce {H2O}") == r"\text{H}_2\text{O}"  # a space before the brace


def test_a_name_that_only_starts_with_ce_is_not_converted():
    assert convert_ce_commands(r"\cell{x}") == r"\cell{x}"


def test_convert_ce_commands_refuses_what_ce_refuses():
    with pytest.raises(CeError):
        convert_ce_commands(r"x = \ce{N2 <=>> NO}")
    with pytest.raises(CeError):
        convert_ce_commands(r"\ce H2O")
    with pytest.raises(CeError):
        convert_ce_commands(r"\ce{H2O")


def test_an_unconverted_ce_does_not_pass_the_latex_check():
    assert has_errors(check_latex(r"\ce{H2O}"))


# ------------------------------------------------------------- bracket-script grouping


@pytest.mark.parametrize(
    ("latex", "grouped"),
    [
        (r"[A]_0", r"{[A]}_0"),
        (r"f(x)", r"f(x)"),
        (r"a_1 b", r"a_1 b"),
    ],
)
def test_bracket_scripts_are_grouped(latex, grouped):
    assert group_delimited_scripts(latex) == grouped


def local(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def parse(latex: str) -> ET.Element:
    return ET.fromstring(safe_latex_to_mathml(latex, "inline"))

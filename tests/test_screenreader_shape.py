"""The MathML shape read by the two screen-reader engines (docs/chemistry.md, "MathML shape";
docs/output.md, "Shape for screen readers"). Needs the engines of
`scripts/speech_oracles/build.sh`; skipped without.

What these pin: MathCAT recognises the shape as chemistry and says the state words, labelled
arrows no longer make it fail, and the degree sign and the overline are read by Speech Rule
Engine as degrees and a bar. The pure-tree rules are in `tests/test_chem_mathml.py` and
`tests/test_mathml_shape.py`.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

from readablestem.pipeline import safe_html
from readablestem.pipeline.chem import ce_to_latex
from readablestem.pipeline.validate import safe_latex_to_mathml

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "screenreader_speech.py"
_spec = importlib.util.spec_from_file_location("screenreader_speech", _SCRIPT)
assert _spec and _spec.loader
so = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = so  # a dataclass looks its module up by name
_spec.loader.exec_module(so)

needs_mathcat = pytest.mark.skipif(
    "mathcat" in so.missing_engines(), reason=f"MathCAT not built: run {so.BUILD_SCRIPT}"
)

CLEAR = "mathcat:ClearSpeak"

# Correct chemistry as the equation step writes it (`\ce`), formulas, ions, states, reactions and
# nuclides MathCAT has a rule for. Each is a whole expression of chemistry, so it carries `intent`.
CORRECT = [
    "H2O",
    "CO2",
    "C6H12O6",
    "Ca(OH)2",
    "Al2(SO4)3",
    "NaCl(s)",
    "NaCl(aq)",
    "H2O(l)",
    "CO2(g)",
    "Na+",
    "Cl-",
    "OH-",
    "H3O+",
    "NH4+",
    "SO4^2-",
    "Fe^3+",
    "[Cu(NH3)4]^2+",
    "CuSO4.5H2O",
    "^{14}_{6}C",
    "^{235}_{92}U",
    "2 H2 + O2 -> 2 H2O",
    "H2 -> O2",
    "N2(g) + 3 H2(g) <=> 2 NH3(g)",
    "HCl(aq) + NaOH(aq) -> NaCl(aq) + H2O(l)",
    "Na+(aq) + Cl-(aq) -> NaCl(s)",
    "CaCO3(s) ->[\\Delta] CaO(s) + CO2(g)",
    "Fe^3+ + e- -> Fe^2+",
    "Ag+(aq) + Cl-(aq) -> AgCl(s)",
    "2 Na(s) + Cl2(g) -> 2 NaCl(s)",
    "CH4(g) + 2 O2(g) -> CO2(g) + 2 H2O(l)",
    "H2O(l) + H2O(l) <=> H3O+(aq) + OH-(aq)",
    "^{14}_{6}C -> ^{14}_{7}N + e-",
    "^{238}_{92}U -> ^{234}_{90}Th + ^{4}_{2}He",
    "Zn(s) + Cu^2+(aq) -> Zn^2+(aq) + Cu(s)",
    "Pb^2+(aq) + 2 I-(aq) -> PbI2(s)",
    "NH3(g) + HCl(g) -> NH4Cl(s)",
]


@needs_mathcat
def test_mathcat_recognises_the_shape_of_correct_chemistry_as_chemistry() -> None:
    mathml = [safe_latex_to_mathml(ce_to_latex(source), "inline") for source in CORRECT]
    readings = so.read_all(mathml, [CLEAR])
    missed = [s for s, m in zip(CORRECT, mathml, strict=True) if not readings[m].chemistry]
    assert len(missed) / len(CORRECT) <= 0.05, missed
    errors = [s for s, m in zip(CORRECT, mathml, strict=True) if readings[m].errors]
    assert errors == []


# What MathCAT says of the MathML the page writes (`safe_html.sanitize_mathml`), as words: a
# temperature by its scale, a quantity times the bracket after it (not "cap k of"), and a unit
# the product reads as one by its name, and only that (the potassium of "mol K" is no kelvin).
# The letters of `f(x)` stay a function. `normalise` drops the decimal point.
@needs_mathcat
@pytest.mark.parametrize(
    ("latex", "said"),
    [
        (r"25\,^\circ\mathrm{C}", "25 degrees celsius"),
        (r"4.7\,\mathrm{g}\,\mathrm{K}\left(\frac{1}{2}\right)", "4 7 grams cap k times 1 half"),
        (r"9.81\,\mathrm{m\,s^{-2}}", "9 81 metres seconds to the negative 2 power"),
        (r"0.12\ \mathrm{mol\ K}", "0 12 moles cap k"),
        (r"5\,\mu\text{m}", "5 micro-metres"),
        (r"M_\odot", "cap m sub sun"),
        (r"36^{+5}_{-4}", "36 positive 5 negative 4"),
        (r"f(x)", "f of x"),
    ],
)
def test_mathcat_reads_the_page_as_the_product_does(latex: str, said: str) -> None:
    page = safe_html.sanitize_mathml(safe_latex_to_mathml(latex, "inline"), display="inline")
    assert page is not None
    assert said in so.normalise(so.read_all([page], [CLEAR])[page].speech[CLEAR])


# The same answers where the page writes them, for a machine without MathCAT: which tokens are
# marked as a unit, the sun or a value with its uncertainty, and that other letters are not.
@pytest.mark.parametrize(
    ("latex", "marked"),
    [
        (r"9.81\,\mathrm{m\,s^{-2}}", [(":unit", "m"), (":unit", "s")]),
        (r"5\,\text{kg},", [(":unit", "kg")]),
        (r"0.12\ \mathrm{mol\ K}", [(":unit", "mol")]),
        (r"5\,\mu\text{m}", [(":unit", "µm")]),
        (r"5\,\Omega", [(":unit", "Ω")]),
        (r"M_\odot", [("sun", "⊙")]),
        (r"36^{+5}_{-4}", [("_($v,$p,$m)", "")]),
        (r"m = 5\,g + \mathrm{rank}\,A", []),
    ],
)
def test_the_page_marks_what_the_reading_takes_for_a_unit(latex: str, marked: list) -> None:
    page = safe_html.sanitize_mathml(safe_latex_to_mathml(latex, "inline"), display="inline")
    assert re.findall(r'intent="([^"]*)"[^>]*>([^<]*)', page or "") == marked

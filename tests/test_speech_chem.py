r"""Chemistry in the speech reading (`pipeline.speech_chem`): formulas, ions, state symbols,
arrows and concentrations as a teacher says them, from the converter's MathML (the model's
`\ce` written out) and from OpenStax's (one `mtext` for "HSO", empty-based charges). What is
not chemistry reads as it did."""

from __future__ import annotations

import pytest

from readablestem.pipeline.chem import convert_ce_commands
from readablestem.pipeline.speech import mathml_to_speech
from readablestem.pipeline.validate import safe_latex_to_mathml


def say(latex: str) -> str:
    return mathml_to_speech(safe_latex_to_mathml(convert_ce_commands(latex), "inline"))


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        # formulas: counts are numbers, element symbols are spelled
        (r"\ce{H2O}", "H 2 O"),
        (r"\ce{CO2}", "C O 2"),
        (r"\ce{C6H12O6}", "C 6 H 12 O 6"),
        (r"\ce{NaCl}", "N a C l"),
        (r"\mathrm{NaHCO_3}", "N a H C O 3"),  # letters that are symbols all the way through
        (r"\ce{Al2(SO4)3}", "A l 2 open parenthesis S O 4 close parenthesis 3"),
        (r"\ce{Ca(OH)2}", "C a open parenthesis O H close parenthesis 2"),
        # ions: the charge is a sign, with its number first
        (r"\ce{Na+}", "N a plus"),
        (r"\ce{Cl-}", "C l minus"),
        (r"\ce{H3O+}", "H 3 O plus"),
        (r"\ce{NH4+}", "N H 4 plus"),
        (r"\ce{SO4^2-}", "S O 4 2 minus"),
        (r"\ce{Fe^3+}", "F e 3 plus"),
        (r"\ce{CH3CO2-}", "C H 3 C O 2 minus"),
        (r"\ce{e-}", "e minus"),
        (
            r"\ce{[Cu(NH3)4]^2+}",
            "open bracket C u open parenthesis N H 3 close parenthesis 4 close bracket 2 plus",
        ),
        # state symbols
        (r"\ce{NaCl(aq)}", "N a C l aqueous"),
        (r"\ce{H2O(l)}", "H 2 O liquid"),
        (r"\ce{CO2(g)}", "C O 2 gas"),
        (r"\ce{SO4^2-(aq)}", "S O 4 2 minus aqueous"),
        # reactions: the arrow is a verb, a plus after a state or a charge is set off
        (r"\ce{2 H2 + O2 -> 2 H2O}", "2, H 2 plus O 2 reacts to form 2, H 2 O"),
        (r"\ce{N2 + 3 H2 <=> 2 NH3}", "N 2 plus 3, H 2 is in equilibrium with 2, N H 3"),
        (
            r"\ce{Ag+(aq) + Cl-(aq) -> AgCl(s)}",
            "A g plus aqueous, plus C l minus aqueous, reacts to form A g C l solid",
        ),
        (
            r"\ce{CaCO3(s) ->[\Delta] CaO(s) + CO2(g)}",
            "C a C O 3 solid, reacts, with heat, to form C a O solid, plus C O 2 gas",
        ),
        (r"\ce{Na+ + Cl- -> NaCl}", "N a plus, plus C l minus reacts to form N a C l"),
        (r"\ce{H2 + I2 <-> 2 HI}", "H 2 plus I 2 left right arrow 2, H I"),
        # two-letter symbols with a count are formulas: the state, the arrow and the brackets read
        (
            r"\mathrm{PCl}_5\rightleftharpoons\mathrm{PCl}_3+\mathrm{Cl}_2",
            "P C l 5 is in equilibrium with P C l 3 plus C l 2",
        ),
        (r"\mathrm{CaCl}_2(aq)", "C a C l 2 aqueous"),
        (
            r"\mathrm{rate}=k[\mathrm{N}_2\mathrm{O}_5]",
            "rate equals k the concentration of N 2 O 5",
        ),
        (
            r"\frac{\Delta[\mathrm{NO}]}{\Delta t}",
            "the fraction cap delta the concentration of N O over cap delta t end fraction",
        ),
        # a thin space after a coefficient does not make a letter of the formula a unit
        (
            r"2\,\mathrm{HI}\rightleftharpoons\mathrm{H}_2+\mathrm{I}_2",
            "2, H I is in equilibrium with H 2 plus I 2",
        ),
        # concentrations
        (
            r"[\ce{H3O+}] = [\ce{OH-}]",
            "the concentration of H 3 O plus equals the concentration of O H minus",
        ),
        (r"[\ce{NH3}]^2", "the concentration of N H 3 squared"),
        (
            r"K = \frac{[\ce{NH3}]^2}{[\ce{N2}][\ce{H2}]^3}",
            "cap K equals the fraction the concentration of N H 3 squared over the"
            " concentration of N 2 the concentration of H 2 cubed end fraction",
        ),
        # one element symbol is the same token as a variable or a name: it is spelled, with no
        # pause, whatever count or state or arrow stands beside it
        (r"3\mathrm{Fe}", "3 F e"),
        (r"2\mathrm{C}", "2 cap C"),
        (r"\mathrm{Pr}(\mathrm{NO}_3)_3", "P r open parenthesis N O 3 close parenthesis 3"),
        (
            r"\mathrm{Y}(s)=\mathrm{H}(s)\mathrm{U}(s)",
            "cap Y open parenthesis s close parenthesis equals cap H open parenthesis s close"
            " parenthesis cap U open parenthesis s close parenthesis",
        ),
        (r"T:\mathrm{V}\rightarrow\mathrm{W}", "cap T colon cap V right arrow cap W"),
        # brackets of lone capitals are brackets: no species, no concentration
        (
            r"[\mathrm{M}]\ddot x+[\mathrm{C}]\dot x+[\mathrm{K}]x=F",
            "open bracket cap M close bracket x double dot plus open bracket cap C close bracket"
            " x dot plus open bracket cap K close bracket x equals cap F",
        ),
        # a charged species is a species too: every bracket of the expression reads alike
        (
            r"K_a=\frac{[\mathrm{H}^+][\mathrm{A}^-]}{[\mathrm{HA}]}",
            "cap K sub a equals the fraction the concentration of H plus the concentration of A"
            " minus over the concentration of H A end fraction",
        ),
        # a formula typed in one group, and a bracket beside a formula of several tokens
        (
            r"K_c=[\mathrm{NO_2}]^2/[\mathrm{N_2O_4}]",
            "cap K sub c equals the concentration of N O 2 squared slash the concentration of"
            " N 2 O 4",
        ),
        # nuclides keep their reading
        (r"\ce{^{14}_{6}C}", "carbon 14, atomic number 6"),
        (
            r"\ce{^{14}_{6}C -> ^{14}_{7}N + e-}",
            "carbon 14, atomic number 6 reacts to form nitrogen 14, atomic number 7 plus e minus",
        ),
    ],
)
def test_chemistry_is_read_as_a_teacher_says_it(latex, speech):
    assert say(latex) == speech


MATHML = "<math xmlns='http://www.w3.org/1998/Math/MathML'>{}</math>"


@pytest.mark.parametrize(
    ("body", "speech"),
    [
        # OpenStax: an ion whose species has a count carries its charge on an empty base
        (
            "<msub><mtext>HSO</mtext><mn>3</mn></msub><msup><mrow></mrow><mtext>−</mtext></msup>"
            "<mo>(</mo><mi>a</mi><mi>q</mi><mo>)</mo>",
            "H S O 3 minus aqueous",
        ),
        # a coefficient and the electron in one token, a charge as text
        (
            "<msup><mtext>Cu</mtext><mn>2+</mn></msup><mo>(</mo><mi>a</mi><mi>q</mi><mo>)</mo>"
            "<mo>+</mo><msup><mrow><mtext>2e</mtext></mrow><mtext>−</mtext></msup>"
            "<mo>⟶</mo><mtext>Cu</mtext><mo>(</mo><mi>s</mi><mo>)</mo>",
            "C u 2 plus aqueous, plus 2, e minus reacts to form C u solid",
        ),
        # the charge of a bracketed species is on the row that holds the opening bracket
        (
            "<mfrac><mrow><msup><mrow><mo>[</mo><mtext>Co</mtext></mrow><mn>2+</mn></msup><mo>]</mo></mrow>"
            "<mrow><msup><mrow><mo>[</mo><mtext>Fe</mtext></mrow><mn>2+</mn></msup><mo>]</mo></mrow></mfrac>",
            "the fraction the concentration of C o 2 plus over the concentration of F e 2 plus"
            " end fraction",
        ),
        # the book's rate law: two brackets of upright formulas (a run of capitals as text, a
        # letter with a count) are concentrations, though neither is a species by itself
        (
            "<mi>k</mi><msup><mrow><mo>[</mo><mtext>NO</mtext><mo>]</mo></mrow><mn>2</mn></msup>"
            "<msup><mrow><mo>[</mo><msub><mtext>O</mtext><mn>2</mn></msub><mo>]</mo></mrow>"
            "<mn>1</mn></msup>",
            "k the concentration of N O squared the concentration of O 2 to the power 1",
        ),
        # the book puts the power of a bracket on the closing bracket alone
        (
            "<mi>k</mi><mo>[</mo><msub><mtext>NO</mtext><mn>2</mn></msub>"
            "<msup><mrow><mo>]</mo></mrow><mi>m</mi></msup>"
            "<msup><mrow><mo>[</mo><mtext>CO</mtext><mo>]</mo></mrow><mi>n</mi></msup>",
            "k the concentration of N O 2 to the power m end power the concentration of C O"
            " to the power n",
        ),
        # the rate of change of a concentration: one bracket of a run of capitals after a delta
        (
            "<mo>−</mo><mfrac><mrow><mtext>Δ</mtext><mrow><mo>[</mo><mrow><mtext>NO</mtext></mrow>"
            "<mo>]</mo></mrow></mrow><mrow><mtext>Δ</mtext><mi>t</mi></mrow></mfrac>",
            "minus the fraction cap delta the concentration of N O over cap delta t end fraction",
        ),
        # an ion saved by an earlier version: the charge on the lowercase letter of the symbol
        (
            '<mn>2</mn><mi mathvariant="normal">A</mi><msup><mi mathvariant="normal">g</mi>'
            "<mo>+</mo></msup><mo>(</mo><mi>a</mi><mi>q</mi><mo>)</mo>",
            "2, A g plus aqueous",
        ),
        # the cell notation bars
        ("<mtext>Pt</mtext><mo>│</mo><mtext>Cu</mtext>", "vertical bar"),
        # a book's space between a number and a unit that is an element symbol too
        ('<mn>300</mn><mtext> </mtext><mi mathvariant="normal">K</mi>', "300 kelvin"),
        # a name applied to an argument is not praseodymium after a number
        ("<mn>2</mn><mi>Pr</mi><mo>(</mo><mi>x</mi><mo>)</mo>", "2 probability"),
        # a book's count as text: the formula with it is a species, so the arrow is a reaction
        (
            "<mtext>NO(</mtext><mi>g</mi><mo>)</mo><mo>+</mo><msub><mtext>O</mtext><mn>3</mn></msub>"
            "<mo>(</mo><mi>g</mi><mo>)</mo><mo>⟶</mo><msub><mrow><mtext>NO</mtext></mrow>"
            "<mtext>2</mtext></msub><mo>(</mo><mi>g</mi><mo>)</mo>",
            "reacts to form N O 2 gas",
        ),
        # a bracket of a bare mtext formula, beside a bracket of a formula with a count
        (
            "<mi>k</mi><msup><mrow><mo>[</mo><mtext>NO</mtext><mo>]</mo></mrow><mn>2</mn></msup>"
            "<msup><mrow><mo>[</mo><msub><mtext>NO</mtext><mn>2</mn></msub><mo>]</mo></mrow>"
            "<mn>1</mn></msup>",
            "the concentration of N O squared the concentration of N O 2 to the power 1",
        ),
        # a nuclide, its symbol italic as a stored page has it, then the arrow
        (
            "<msubsup><mrow /><mn>1</mn><mn>3</mn></msubsup><mi>H</mi><mi>⟶</mi>"
            "<msubsup><mrow /><mn>2</mn><mn>3</mn></msubsup><mi>H</mi><mi>e</mi>",
            "hydrogen 3, atomic number 1 reacts to form",
        ),
    ],
)
def test_openstax_shaped_mathml_is_read_the_same_way(body, speech):
    said = mathml_to_speech(MATHML.format(body))
    assert speech in said


@pytest.mark.parametrize(
    ("latex", "speech"),
    [
        (r"\mathrm{H}", "cap H"),  # one upright letter is not chemistry
        (r"\mathrm{Hz}", "Hz"),  # one upright word is one token
        (r"e^{-kt}", "e to the power minus k t end power"),
        (r"x^2 + 1", "x squared plus 1"),
        (r"[x]^2", "open bracket x close bracket squared"),
        (r"[A]_0", "open bracket cap A close bracket sub 0"),
        (r"[\mathrm{A}]", "open bracket cap A close bracket"),  # no species in a bracket
        # one upright capital with a script, and an upright e with a power, are not formulas
        (r"\mathrm{B}_0", "cap B sub 0"),
        (
            r"y=\mathrm{C}_1 e^{x}+\mathrm{C}_2",
            "y equals cap C sub 1 end sub e to the power x end power plus cap C sub 2",
        ),
        (r"\mathrm{F}_1+\mathrm{F}_2", "cap F sub 1 end sub plus cap F sub 2"),
        (r"3\mathrm{e}^{i\pi}", "3 e to the power i pi end power"),
        (r"2^{3+}", "2 to the power 3 plus"),
        (r"5\ \mathrm{m/s}", "5 meters per second"),
        (r"a \to b", "a right arrow b"),
        # an implication is logic, not a reaction, and a subscript of 1 is no count
        (
            r"\mathrm{Fr}_1>1\implies\text{supercritical}",
            "F r sub 1 greater than 1 implies supercritical",
        ),
        # a name of a dimensionless group keeps its index, and capitals that spell element symbols
        # are letters, not a word
        (r"\mathrm{Re}_2", "R e sub 2"),
        (r"\text{CO}+\text{NO}", "C O plus N O"),
        # a letter below a run of capitals is an index, in a row that is no chemistry
        (
            r"\mathrm{SS}_{\mathrm{T}}=\mathrm{SS}_{\mathrm{B}}+\mathrm{SS}_{\mathrm{W}}",
            "S S sub cap T equals S S sub cap B end sub plus S S sub cap W",
        ),
        # a run of capitals indexed anywhere in the expression is indexed everywhere in it
        (
            r"\mathrm{CF}_0+\mathrm{CF}_1+\mathrm{CF}_2",
            "C F sub 0 end sub plus C F sub 1 end sub plus C F sub 2",
        ),
        # an author's space ends a formula: the letter before it is not part of `HCl`
        (r"0.1\,\mathrm{M}\ \mathrm{HCl}", "0.1 cap M H C l"),
        # a mass number before a letter with a script is no nuclide, a count no formula
        (
            r"{}^{2}\mathrm{B}_{2}[(xy)]\rightarrow{}^{2}\mathrm{E}[(xz,yz)]",
            "superscript 2 cap B sub 2 end sub open bracket open parenthesis x y close parenthesis"
            " close bracket right arrow superscript 2 cap E open bracket open parenthesis x z"
            " comma y z close parenthesis close bracket",
        ),
        (r"{}^{14}_{6}\mathrm{C}", "carbon 14, atomic number 6"),
    ],
)
def test_what_is_not_chemistry_reads_as_before(latex, speech):
    assert say(latex) == speech

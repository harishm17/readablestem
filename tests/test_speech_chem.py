r"""Chemistry in the speech reading (`pipeline.speech_chem`): formulas, ions, state symbols,
arrows and concentrations as a teacher says them, from the converter's MathML (the model's
`\ce` written out) and from OpenStax's (one `mtext` for "HSO", empty-based charges). What is
not chemistry reads as it did."""

from __future__ import annotations

import sys

import pytest

from readablestem.pipeline import speech_chem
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
        (r"\ce{S8}", "S 8"),  # stated as chemistry, so one letter with a count is a formula too
        (r"\mathrm{NaHCO_3}", "N a H C O 3"),  # letters that are symbols all the way through
        # ions: the charge is a sign, with its number first
        (r"\ce{Na+}", "N a plus"),
        (r"\ce{CH3CO2-}", "C H 3 C O 2 charge minus"),
        # a numbered charge says so, however its formula is grouped
        (r"\text{Al}^{3+}", "A l charge 3 plus"),
        (r"\mathrm{SO_4}^{2-}", "S O 4 charge 2 minus"),
        (
            r"[\text{CoI}(\text{NH}_3)_5]",
            "open bracket cobalt iodine open parenthesis N H 3 close parenthesis 5 close bracket",
        ),
        (r"{\text{NH}_4}^+", "N H 4 charge plus"),
        (r"\ce{CO2(g)}", "C O 2 gas"),
        (r"\mathrm{NO}(aq)", "N O aqueous"),  # the state typed as maths
        (r"\ce{Na+ + Cl- -> NaCl}", "N a plus, plus C l minus reacts to form N a C l"),
        # two-letter symbols with a count are formulas: the state, the arrow and the brackets read
        (
            r"\mathrm{PCl}_5\rightleftharpoons\mathrm{PCl}_3+\mathrm{Cl}_2",
            "P C l 5 is in equilibrium with P C l 3 plus C l 2",
        ),
        (r"\mathrm{CaCl}_2(aq)", "C a C l 2 aqueous"),
        # where a species is (adsorbed), below one letter, is no index of the oxygen in the others
        (
            r"\mathrm{O}_{\mathrm{ads}}+\mathrm{CO}\to\mathrm{CO_2}",
            "cap O sub ads end sub plus C O reacts to form C O 2",
        ),
        (
            r"\mathrm{rate}=k[\mathrm{N}_2\mathrm{O}_5]",
            "rate equals k open bracket N 2 O 5 close bracket",
        ),
        (
            r"\frac{\Delta[\mathrm{NO}]}{\Delta t}",
            "the fraction cap delta open bracket N O close bracket over cap delta t end fraction",
        ),
        # a thin space after a coefficient does not make a letter of the formula a unit
        (
            r"2\,\mathrm{HI}\rightleftharpoons\mathrm{H}_2+\mathrm{I}_2",
            "2, H I is in equilibrium with H 2 plus I 2",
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
            "cap K sub a equals the fraction open bracket H plus close bracket open bracket A minus"
            " close bracket over open bracket H A close bracket end fraction",
        ),
        # a formula typed in one group, and a bracket beside a formula of several tokens
        (
            r"K_c=[\mathrm{NO_2}]^2/[\mathrm{N_2O_4}]",
            "cap K sub c equals open bracket N O 2 close bracket squared slash"
            " open bracket N 2 O 4 close bracket",
        ),
        (
            r"\ce{^{14}_{6}C -> ^{14}_{7}N + e-}",
            "carbon 14, atomic number 6 reacts to form nitrogen 14, atomic number 7 plus e minus",
        ),
        # a line is a bond where what stands beside it has one to give, in one formula all of them
        (r"\mathrm{RC \equiv N}", "R C triple bond N"),
        (r"\mathrm{O{=}CH{-}CH_3}", "O double bond C H single bond C H 3"),
        (
            r"\mathrm{Ph{-}C({=}O){-}CH_3}",
            "P h single bond C open parenthesis double bond O close parenthesis single bond C H 3",
        ),
        (
            r"\mathrm{R{-}C{\equiv}C{:}^{\ominus}} \qquad \mathrm{R{-}CH_2{-}CH_3}",
            "R single bond C triple bond C lone pair, circled minus,"
            " R single bond C H 2 single bond C H 3",
        ),
        (r"-\mathrm{OH}, -\mathrm{CH_3}", "single bond O H comma single bond C H 3"),
        (r"\mathrm{R-OH}", "R single bond O H"),
        # (as `\ce{CH2=CH2 + H2 -> CH3-CH3}` is written out)
        (
            r"\text{CH}_2{=}\text{CH}_2 + \text{H}_2 \longrightarrow \text{CH}_3{-}\text{CH}_3",
            "C H 2 double bond C H 2 plus H 2 reacts to form C H 3 single bond C H 3",
        ),
        # concentrations, ions and definitions have no bond between them
        (
            r"[\mathrm{H^+}] = [\mathrm{OH^-}]",
            "open bracket H plus close bracket equals open bracket O H minus close bracket",
        ),
        (r"\mathrm{Na^+ - K^+}", "N a plus minus K plus"),
        (
            r"\begin{aligned}\text{gas}&=\mathrm{CO_2}\\ \text{ion}&=\mathrm{Cl^-}\end{aligned}",
            "line 1: gas equals C O 2; line 2: ion equals C l minus",
        ),
        (r"\mathrm{R = CH_3}", "cap R equals C H 3"),
        # between whole molecules, metals or nuclides it joins two names
        (r"\alpha_{\mathrm{CO_2-CH_4}}", "alpha sub C O 2 hyphen C H 4 end sub"),
        (r"\mathrm{K-Ar}", "K hyphen A r"),
        # a charge typed before its formula, after another ion
        (r"\mathrm{Na^+\,^-NH_2}", "N a plus, superscript minus N H 2"),
        # a word that is a symbol too
        (
            r"\mathrm{A} \xrightarrow{\text{In }\mathrm{NH_3}} \mathrm{B}",
            "cap A right arrow with In N H 3 above, cap B",
        ),
        # an open bond at the end of a group, and a lone pair above its atom
        (r"\text{H}_3\text{C}{-}", "H 3 C single bond"),
        (r"\mathrm{H_2PO_4-}", "H 2 P O 4 minus"),
        (r"\mathrm{CH_3\ddot{O}H}", "C H 3 O, lone pair, H"),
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
        # the book puts the power of a bracket on the closing bracket alone
        (
            "<mi>k</mi><mo>[</mo><msub><mtext>NO</mtext><mn>2</mn></msub>"
            "<msup><mrow><mo>]</mo></mrow><mi>m</mi></msup>"
            "<msup><mrow><mo>[</mo><mtext>CO</mtext><mo>]</mo></mrow><mi>n</mi></msup>",
            "k open bracket N O 2 close bracket to the power m end power"
            " open bracket C O close bracket"
            " to the power n",
        ),
        # the rate of change of a concentration: one bracket of a run of capitals after a delta
        (
            "<mo>−</mo><mfrac><mrow><mtext>Δ</mtext><mrow><mo>[</mo><mrow><mtext>NO</mtext></mrow>"
            "<mo>]</mo></mrow></mrow><mrow><mtext>Δ</mtext><mi>t</mi></mrow></mfrac>",
            "minus the fraction cap delta open bracket N O close bracket"
            " over cap delta t end fraction",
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
            "open bracket N O close bracket squared"
            " open bracket N O 2 close bracket to the power 1",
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
        # a procedure's name is a word, though each of its letters is an element
        (r"\text{UNION}(x, y)", "UNION open parenthesis x comma y close parenthesis"),
        (r"\mathrm{GET}(x)", "GET open parenthesis x close parenthesis"),
        (r"\mathrm{GET}_1(x)", "GET sub 1 end sub open parenthesis x close parenthesis"),
        (r"\mathrm{POP}(s)", "POP open parenthesis s close parenthesis"),
        (r"[\mathrm{A}]", "open bracket cap A close bracket"),  # no species in a bracket
        # a line that is a minus, a relation or a ratio
        (r"\mathrm{B-V}", "cap B minus cap V"),
        (r"\mathrm{PC = PB}", "P C equals P B"),
        (r"\mathrm{P \equiv Q}", "cap P is equivalent to cap Q"),
        (r"-\mathrm{H_2O}", "minus H 2 O"),
        (r"-\mathrm{Ca^{2+}}", "minus C a charge 2 plus"),
        (r"\mathrm{NO_2 = N_2O_4}", "N O 2 equals N 2 O 4"),
        # one upright capital with a script, and an upright e with a power, are not formulas
        (r"\mathrm{B}_0", "cap B sub 0"),
        (
            r"y=\mathrm{C}_1 e^{x}+\mathrm{C}_2",
            "y equals cap C sub 1 end sub e to the power x end power plus cap C sub 2",
        ),
        (r"\mathrm{F}_1+\mathrm{F}_2", "cap F sub 1 end sub plus cap F sub 2"),
        (r"3\mathrm{e}^{i\pi}", "3 e to the power i pi end power"),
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
            "cap S cap S sub cap T equals cap S cap S sub cap B end sub plus cap S cap S sub cap W",
        ),
        # a run of capitals indexed anywhere in the expression is indexed everywhere in it
        (
            r"\mathrm{CF}_0+\mathrm{CF}_1+\mathrm{CF}_2",
            "C F sub 0 end sub plus C F sub 1 end sub plus C F sub 2",
        ),
        # an author's space ends a formula: the letter before it is not part of `HCl`
        (r"0.1\,\mathrm{M}\ \mathrm{HCl}", "0.1 molar H C l"),
        # a mass number before a letter with a script is no nuclide, a count no formula
        (
            r"{}^{2}\mathrm{B}_{2}[(xy)]\rightarrow{}^{2}\mathrm{E}[(xz,yz)]",
            "superscript 2 cap B sub 2 end sub open bracket open parenthesis x y close parenthesis"
            " close bracket right arrow superscript 2 cap E open bracket open parenthesis x z"
            " comma y z close parenthesis close bracket",
        ),
        (r"{}^{14}_{6}\mathrm{C}", "carbon 14, atomic number 6"),
        (r"\mathrm{F_2}", "cap F sub 2"),  # a force, wherever the brace closes
        (
            r"\mathrm{P_1V_1}=\mathrm{P_2V_2}",
            "cap P sub 1 end sub cap V sub 1 equals cap P sub 2 end sub cap V sub 2",
        ),
    ],
)
def test_what_is_not_chemistry_reads_as_before(latex, speech):
    assert say(latex) == speech


@pytest.mark.parametrize(("letter", "line"), [("C", "-"), ("\u0394", "")])
def test_the_work_for_a_row_grows_with_its_length_and_not_with_its_square(letter, line):
    """What a whole row is (a chain of bonds, a run of capitals) is asked once for the row."""

    def work(length: int) -> int:
        between = f"<mo>{line}</mo>" if line else ""
        row = between.join([f'<mi mathvariant="normal">{letter}</mi>'] * length)
        calls = 0

        def count(frame, event, _arg):
            nonlocal calls
            calls += event == "call" and frame.f_code.co_filename == speech_chem.__file__

        before = sys.getprofile()
        sys.setprofile(count)
        try:
            mathml_to_speech(f"<math><mrow>{row}</mrow></math>")
        finally:
            sys.setprofile(before)
        return calls

    assert work(120) < 3 * work(60)

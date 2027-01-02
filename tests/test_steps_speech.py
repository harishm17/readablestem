"""MathML -> speech: every gold equation reads without error, plus targeted rules."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from readablestem.core.types import Element, Kind
from readablestem.pipeline.speech import SpeechError, mathml_to_speech
from readablestem.pipeline.validate import safe_latex_to_mathml
from readablestem.source.ltx_reader import equation_fix

REPO = Path(__file__).resolve().parents[1]
GOLD = [
    record
    for path in sorted((REPO / "data" / "gold" / "openstax").rglob("*.jsonl"))
    for record in map(json.loads, path.read_text(encoding="utf-8").splitlines())
    if record["kind"] == "equation"
]
NS = 'xmlns="http://www.w3.org/1998/Math/MathML"'


def say(latex: str) -> str:
    """The reading of LaTeX, or of MathML given as it is (a book's, a stored one)."""
    return mathml_to_speech(latex if latex.startswith("<math") else safe_latex_to_mathml(latex))


# 9.81 metres times seconds to the minus 2 as MathML writes the product (an invisible times),
# and the same letters as one token (milliseconds)
_UPRIGHT = '<mi mathvariant="normal">{}</mi>'
_MINUS_2 = "<mrow><mo>&#x2212;</mo><mn>2</mn></mrow>"
TIMES_UNITS = (
    f"<math {NS}><mn>9.81</mn><mtext> </mtext>{_UPRIGHT.format('m')}<mo>&#x2062;</mo>"
    f"<msup>{_UPRIGHT.format('s')}{_MINUS_2}</msup></math>"
)
ONE_UNIT = f"<math {NS}><mn>9.81</mn><mtext> </mtext><msup><mi>ms</mi>{_MINUS_2}</msup></math>"


def gold(suffix: str) -> str:
    return next(r["mathml"] for r in GOLD if r["id"].endswith(suffix))


def test_every_gold_equation_has_speech():
    for record in GOLD:
        speech = mathml_to_speech(record["mathml"])
        assert speech.strip(), record["id"]
        assert "<" not in speech and "\\" not in speech, record["id"]


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        # fractions
        (r"\frac{a}{b}", "a over b"),
        (r"\frac{a + b}{c}", "the fraction a plus b over c end fraction"),
        # powers and subscripts
        (r"x^2", "x squared"),
        (r"x^n", "x to the power n"),
        (r"x_{i+1}", "x sub i plus 1 end sub"),
        (r"\sqrt{a}+b", "the square root of a end root plus b"),
        (r"|x|+1", "the absolute value of x end absolute value plus 1"),
        # bars that can be signs of their own are not called an absolute value
        (r"a|b, c|d", "a vertical bar b comma c vertical bar d"),
        (r"\|x\|", "the norm of x"),
        # a bar before an absolute value in set braces is "such that"; with its own pair first
        # the third bar is
        (
            r"\{x | |x|<1\}",
            "open brace x such that the absolute value of x less than 1 close brace",
        ),
        # ions: the charge needs no "end power"; a nuclide is read as the element (the data
        # of `speech_nuclides`), and one that is not known keeps its numbers before its symbol
        (r"\text{SO}_4^{2-}", "S O 4 charge 2 minus"),
        (r"{}^{14}_{6}\text{C}", "carbon 14, atomic number 6"),
        (r"\sqrt{x^2 + y^2}", "the square root of x squared plus y squared end root"),
        (r"\sqrt[n]{x}", "the root of index n of x"),
        # a value with its uncertainty is no subscript and power; indices and limits are not one
        (r"36^{+5}_{-4}\,\text{km}", "36, within plus 5 and minus 4, kilometers"),
        (r"6.9^{+0.5}_{-0.4}", "6.9, within plus 0.5 and minus 0.4"),
        (r"T^{+1}_{-1}", "cap T sub minus 1 end sub to the power plus 1"),
        (r"[x]_{-1}^{+1}", "open bracket x close bracket sub minus 1 end sub to the power plus 1"),
        # the circled dot below a letter is the sun, between two terms the operator
        (r"M_\odot + a \odot b", "cap M sub sun plus a circled dot operator b"),
        # large operators with limits
        (r"\sum_{i=1}^{n} i", "the sum from i equals 1 to n of i"),
        # a script on a name that takes limits is said, not dropped
        (r"\max^2 f", "the maximum squared of f"),
        (r"\max_x^2 f", "the maximum squared over x of f"),
        (r"\sup^{*} f", "the supremum star of f"),
        (r"2\mathrm{min}^2(x)", "2 the minimum squared of open parenthesis x close parenthesis"),
        # operators and relations
        (r"a - b", "a minus b"),
        (r"a \leq b", "a less than or equal to b"),
        # letters, Greek, fonts, accents
        (r"\Delta t", "cap delta t"),
        (r"\mathbf{d}", "bold d"),
        (r"\mathbf{0}+{\bf 1}+x_{\mathbf{a}}", "bold 0 plus bold 1 plus x sub bold a"),
        # functions and text
        (r"\sin x", "sine x"),
        (
            r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}",
            "the 2 by 2 matrix; row 1: a, b; row 2: c, d; end matrix",
        ),
        # a negated relation is the one sign, said as what it says
        (r"a \not\in B", "a is not an element of cap B"),
        (r"\{x \mid x>0\}", "open brace x such that x greater than 0 close brace"),
        (r"\mathbf{a} \cdot \mathbf{b}", "bold a dot bold b"),
        (r"A^T", "cap A transpose"),
        # sentence punctuation at the end is not read
        (r"x = 1.", "x equals 1"),
        # a sign said by where it stands: `!` after ∃, `!=` with a space before it, ⊥ alone,
        # `\star` as a script, `\arg\max` as one operator
        (r"\exists! x", "there exists a unique x"),
        (r"x != y \ne z, n!=6", "x not equal to y not equal to z comma n factorial equals 6"),
        # with another factorial beside it, the spaced `!=` is one too; `\exists!`, code's `!p`
        # and the space `\!` are no factorials
        (
            "n != n(n-1)!",
            "n factorial equals n open parenthesis n minus 1 close parenthesis factorial",
        ),
        (r"\exists! x\! != y", "there exists a unique x not equal to y"),
        (r"!p \land x != y", "not p and x not equal to y"),
        (r"x \triangleq \top \bot", "x is defined as top bottom"),
        (r"x^\star", "x star"),
        (r"\arg\max_x f", "the arg max over x of f"),
        # a T over a vector or a matrix is its transpose, over a Greek letter alone an index
        (r"\theta^T x + y^T", "theta transpose x plus y transpose"),
        (r"\gamma^T", "gamma superscript cap T"),
        (r"x^\top y", "x transpose y"),
        (
            r"X^T = (X_1, X_T)",
            "cap X superscript cap T equals open parenthesis cap X sub 1 comma cap X sub cap T"
            " close parenthesis",
        ),
        (r"\sum^{n}\limits_{i=1} x_i", "the sum from i equals 1 to n of x sub i"),
        (r"\mathop{\arg\min}\limits_{\theta} L", "the arg min over theta of cap L"),
        (r"\mathop{ }x", "x"),
        (r"100, 010, 001", "100 comma 010 comma 001"),  # strings, no thousands
        (r"x = 30,000", "x equals 30,000"),
        (r"q_l{}^\top k", "q sub l end sub transpose k"),
        (r"\sigma{}_{\mathrm{T}}", "sigma subscript cap T"),
        (
            r"\frac{\vec{a} + \vec{b}}{2} \cdot \vec{c}",
            "the fraction vector a plus vector b over 2 end fraction dot vector c",
        ),
        (
            r"\frac{\partial U}{\partial \vec{r}} \cdot \vec{s}",
            "the fraction partial cap U over partial vector r end fraction dot vector s",
        ),
        (
            r"\frac{\vec{u} \cdot \vec{v}}{\vec{v} \cdot \vec{v}} \cdot \vec{v}",  # (an amount)
            "the fraction vector u dot vector v over vector v dot vector v end fraction times"
            " vector v",
        ),
        (r"X \lrcorner \omega", "cap X interior product omega"),
        (
            r"\begin{bmatrix} - & a & - \\ - & b & - \end{bmatrix}",
            "the 2 by 3 matrix; row 1: dash, a, dash; row 2: dash, b, dash; end matrix",
        ),
        (
            r"(X\beta)^T",
            "open parenthesis cap X beta close parenthesis transpose",
        ),
        (r"C^{0,\beta}", "cap C superscript 0 comma beta end superscript"),
        (r"x^{\alpha}", "x superscript alpha"),
        (
            r"|\text{Perm}(n)|",
            "vertical bar Perm open parenthesis n close parenthesis vertical bar",
        ),
        (r"(1+Rh)^T", "open parenthesis 1 plus cap R h close parenthesis superscript cap T"),
        (
            r"(u^n)_{n \ge 0}",
            "open parenthesis u superscript n close parenthesis"
            " sub n greater than or equal to 0 end sub",
        ),
        (
            r"E(\{X\}^2 \mid \theta)",
            "cap E open parenthesis open brace cap X close brace squared"
            " given theta close parenthesis",
        ),
        (
            r"\begin{cases} 1 & \text{si } v \le 0 \\ 0 & \text{sinon} \end{cases}",
            "cases: case 1: 1, si v less than or equal to 0; case 2: 0, sinon; end cases",
        ),
        # and over any letter where T counts something in the same expression
        (r"p^T s_T", "p superscript cap T end superscript s sub cap T"),
        # the numbers over one letter, added up, are its powers
        (
            r"x^0 + x^1 + x^2",
            "x to the power 0 end power plus x to the power 1 end power plus x squared",
        ),
        # a number says its style once, with its thousands and its percent sign
        (r"\mathbf{12{,}345.6} + \mathbf{25\%}", "bold 12,345.6 plus bold 25 percent"),
        # the bar that closes a pair is no "evaluated from ... to"
        (r"|a-b|_w^2", "vertical bar a minus b vertical bar sub w end sub squared"),
        # and over a bracket beside itself; what something is an element of has no powers
        (
            r"(x-a)(x-a)^T",
            "open parenthesis x minus a close parenthesis open parenthesis x minus a close "
            "parenthesis transpose",
        ),
        (r"p \in S^n", "p is an element of cap S superscript n"),
        # a number in bars has an order or a size; the dots of a tower multiply nothing
        (r"|5| = 6", "vertical bar 5 vertical bar equals 6"),
        (
            r"3^{\cdot^{\cdot^{3}}}",
            "3 to the power dot superscript dot superscript 3 end superscript end superscript "
            "end power",
        ),
        (r"\vee_{i} X_i", "vee sub i end sub cap X sub i"),
        # what a sequence runs over is no script of its bracket
        (r"(x_i)_{i=1}^{N}", "open parenthesis x sub i close parenthesis from i equals 1 to cap N"),
        # the bar of a probability is "given", and a scope ends before a ket's bar
        (r"P\{A | B\}", "cap P open brace cap A given cap B close brace"),
        (
            r"\sqrt{n}|m\rangle",
            "the square root of n end root ket m",
        ),
        # states: a bra, a ket, an operator between them, and the size of the number they make
        (r"\langle m|X|n+1\rangle", "bra m, cap X ket n plus 1 end ket"),
        (
            r"|\langle f|i\rangle|^2 = 1",
            "the absolute value of bra f ket i end absolute value squared equals 1",
        ),
        (r"|n\rangle\langle n|, |m\rangle", "ket n bra n comma ket m"),
        # but no group's relations, and no size after a comma
        (
            r"\langle a \mid a^n \rangle",
            "open angle bracket a vertical bar a to the power n close angle bracket",
        ),
        (
            r"\langle x, |y| \rangle",
            "open angle bracket x comma the absolute value of y close angle bracket",
        ),
        # bars round a set or a mean may be its size: said as the bars they are
        (
            r"|\{1,2\}| = 2",
            "vertical bar open brace 1 comma 2 close brace vertical bar equals 2",
        ),
        (r"\{1, ..., N\}", "open brace 1 comma dot dot dot comma cap N close brace"),
        (r"n \to \infty", "n approaches infinity"),
        # a label over a letter is no power, a fraction is; a unit's letters stay the unit's
        (
            r"x^{(k)} + F^{1/2}",
            "x superscript open parenthesis k close parenthesis end superscript plus cap F to the "
            "power 1 slash 2 end power",
        ),
        (r"5\ \text{mol K}", "5 moles cap K"),
        (r"8.3\ \text{J mol}^{-1}\text{ K}^{-1}", "8.3 joules per mole kelvin"),
        # between two numbers the tilde is a range; a square apart at the end closes a proof
        (r"1 \sim 10", "1 to 10"),
        (r"a = b \quad \square", "a equals b, end of proof"),
        (r"a=b\;\;c=d", "a equals b, c equals d"),
        (r"a + \square", "a plus square"),
        # a matrix whose size the dots leave open is given none
        (
            r"\begin{bmatrix} 1 & \cdots \\ \vdots & 4 \end{bmatrix}",
            "the matrix; row 1: 1, dot dot dot; row 2: vertical dots, 4; end matrix",
        ),
        # a sign that means one thing here and another there is said as printed
        (r"|A - \lambda I|", "vertical bar cap A minus lambda cap I vertical bar"),
        (r"|x| + |S|", "vertical bar x vertical bar plus vertical bar cap S vertical bar"),
        (r"f \sim g", "f tilde sign g"),
        (r"c\{2|1\}", "c open brace 2 vertical bar 1 close brace"),
        (r"A^c", "cap A superscript c"),
        (r"\nabla U \times A", "nabla cap U cross cap A"),
        (r"\oplus_{j=1}^{2} V", "circled plus from j equals 1 to 2 end limits cap V"),
        # a fraction says where it ends when something follows, and a product below it is one
        (r"\frac{a}{b} + c", "the fraction a over b end fraction plus c"),
        (r"\frac{a}{bc}", "the fraction a over b c end fraction"),
        (r"100\,{}^1/_s", "100 the fraction 1 over s end fraction"),
        # A ruled grid of quantities set equal to one is a unit conversion.
        (
            r"\begin{array}{c|c} 67\ \text{miles} & 1\ \text{km} \\ \hline"
            r" & 0.621\ \text{miles} \end{array} = 108\ \text{km}",
            "the fraction 67 miles times 1 kilometer over 0.621 miles end fraction"
            " equals 108 kilometers",
        ),
        # An x typed between two numbers is the times sign.
        (r"4.35\text{X}10^2", "4.35 times 10 squared"),
        (r"\text{C}=\text{O}", "C double bond O"),
        (r"\frac{dy}{dx}", "d y over d x"),
        # a letter in brackets, a sign or a capital over an accent is no power
        (r"A^{[k-1]}", "cap A superscript open bracket k minus 1 close bracket"),
        (r"0^{+}", "0 superscript plus"),
        (r"\dot{q}^{A}", "q dot superscript cap A"),
        # scripts on the second bar of a norm are its own, not limits
        (r"\|f\|_{L}^2", "the norm of f end norm sub cap L end sub squared"),
        # an upright letter is said as an italic one is
        (r"T_{\text{F}}", "cap T sub cap F"),
        # a label over a sign ends before what follows
        (r"X \xrightarrow{f} Y", "cap X right arrow with f above, cap Y"),
        (r"\mathrm{Re}\{H\}", "the real part of open brace cap H close brace"),
        # units: a product below the line, a word, a letter that is another unit too
        (r"5\ \text{J/kg}{\cdot}\text{K}", "5 joules per kilogram kelvin"),
        (r"2\ \text{J/photon}", "2 joules per photon"),
        (r"0.512\ \text{K/m}", "0.512 K/m"),
        (r"10\text{V}", "10 volts"),
        # a comma between thousands is the number's, between two numbers a comma
        (r"30{,}000 + 1,234", "30,000 plus 1 comma 234"),
        # a meaning is said only where the formula itself proves it: as printed otherwise
        (r"4\text{s}^1", "4 s superscript 1"),
        (r"4\,\text{s}^2", "4 seconds squared"),
        (r"326\,\text{ms}^{-1}", "326 ms to the power minus 1"),
        (r"\text{t}_{2\text{g}}^3", "t sub 2 g end sub cubed"),
        (r"\text{N}_2 + \text{O}^*", "N 2 plus cap O star"),
        (r"q = C * T = 4 * 8", "q equals cap C times cap T equals 4 times 8"),
        (r"\mu_{Y \mid x}", "mu sub cap Y vertical bar x end sub"),
        (r"3 \mid n", "3 divides n"),
        (
            r"\{|f(x)| \mid x \in K\}",
            "open brace the absolute value of f open parenthesis x close parenthesis"
            " end absolute value such that x is an element of cap K close brace",
        ),
        (r"P(1 - |x|)", "cap P open parenthesis 1 minus the absolute value of x close parenthesis"),
        (r"A^{\mathrm{t}}", "cap A superscript t"),
        (r"\Gamma^i + x^i", "cap gamma superscript i end superscript plus x superscript i"),
        (r"y \sim \chi^2_p", "y is distributed as chi sub p end sub squared"),
        (r"\Delta^\circ\text{C}", "cap delta degrees Celsius"),
        (r"\Delta G^\circ_r = 0", "cap delta cap G sub r end sub standard equals 0"),
        (r"5^2\mathrm{S}_{1/2}", "5 superscript 2 end superscript cap S sub 1 slash 2 end sub"),
        (r"\nVdash \otimes A", "double-struck 1 circled times cap A"),
        (
            r"(g \circ f)^{-1} = e_j^m",
            "open parenthesis g composed with f close parenthesis superscript minus 1"
            " equals e sub j end sub superscript m",
        ),
        (r"\mathrm{J/g}^\circ\mathrm{C}", "cap J slash g degrees cap C"),
        # a script is a power where it can be nothing else, on a name it is a superscript
        (
            r"F^{\mu\nu} = L^p(X) + f^{-1}(V)",
            "cap F superscript mu nu end superscript equals cap L superscript p end superscript"
            " open parenthesis cap X close parenthesis plus f superscript minus 1 end superscript"
            " open parenthesis cap V close parenthesis",
        ),
        (
            r"K^0 + x^0 + \lambda^n",
            "cap K superscript 0 end superscript plus x superscript 0 end superscript"
            " plus lambda to the power n",
        ),
        (r"x'^2 + G^{\circ\prime}", "x prime squared plus cap G superscript circle prime"),
        (r"f^* g", "f superscript star end superscript g"),
        # a dot between letters is a dot, between amounts a product; a slash is a slash
        (r"u \times v \cdot w", "u cross v dot w"),
        (r"2 \cdot x + y \cdot z", "2 times x plus y times z"),
        (r"\dot{m} \cdot g", "m dot times g"),
        (r"\mathbb{Z}/n", "double-struck cap Z slash n"),
        # what stands beside a sign says what it is
        (r"\{n : a \mid n\}", "open brace n colon a vertical bar n close brace"),
        (r"X \perp\!\!\!\perp Y", "cap X is independent of cap Y"),
        (r"S \Rightarrow^* w", "cap S double right arrow superscript star w"),
        (r"\left.x\right\}_a^b", "x close brace from a to b"),
        (r"{n \brace k}", "open brace n above k close brace"),
        (r"20\frac34", "20 and 3 over 4"),
        (
            r"\text{Zn}|\text{Zn}^{2+}||\text{Cu}^{2+}|\text{Cu}",
            "Z n vertical bar Z n charge 2 plus"
            " double vertical bar C u charge 2 plus vertical bar C u",
        ),
        (
            r"{}^2P_{3/2} \to {}^2S",
            "superscript 2 cap P sub 3 slash 2 end sub right arrow superscript 2 cap S",
        ),
        (r"5\ \text{kN (C)}", "5 kN (C)"),
        (r"34^\circ\,\text{N}", "34 degrees cap N"),
        # what the rest of the expression shows a script or a sign to be
        (r"1s^2\,2p^6", "1 s 2, 2 p 6"),
        (
            r"dx^\alpha + \mathbf{h}^1 + \mathbf{W}^2 + v_f^2",
            "d x superscript alpha end superscript plus bold h superscript 1 end superscript"
            " plus bold cap W superscript 2 end superscript plus v sub f end sub superscript 2",
        ),
        (r"\frac12 mv_f^2", "the fraction 1 over 2 end fraction m v sub f end sub squared"),
        (r"v^\pi(s)", "v superscript pi end superscript open parenthesis s close parenthesis"),
        (r"v \wedge w = -w \wedge v", "v wedge w equals minus w wedge v"),
        (r"x > 0 \wedge y + 1 < 3", "x greater than 0 and y plus 1 less than 3"),
        (r"G \cong H", "cap G equals with a tilde above cap H"),
        (r"\triangle A \cong \triangle B", "triangle cap A is congruent to triangle cap B"),
        (r"a^{<t>}", "a superscript open angle bracket t close angle bracket"),
        (r"{}^{206}\text{Pb}/^{238}\text{U}", "lead 206 slash uranium 238"),
        (r"{}^{99m}\mathrm{Tc}", "technetium 99m"),
        (
            r"\text{mg}\,\text{kg}^{-1}\,\text{d}^{-1}",
            "mg kg to the power minus 1 end power d to the power minus 1",
        ),
        # an operator with its limits, and a line over or under it
        (
            r"A \big\downarrow \lim_{\to I} D",
            "cap A down arrow the limit over right arrow cap I of cap D",
        ),
        (r"\limsup_{n \to \infty} a_n", "the limit superior as n approaches infinity of a sub n"),
        (r"\max_{f : X \to Y} g", "the maximum over f colon cap X right arrow cap Y of g"),
        (r"\underline{\int_a^b} f", "the lower integral from a to b of f"),
        (r"\overline{\int}_a^b f", "the upper integral from a to b of f"),
        # what a sign is where an operand is missing
        (r"\neg\bot", "not bottom"),
        (
            r"\frac{\bot}{x} + E_{1\bot}",
            "the inference from bottom, infer x end inference plus cap E sub 1 perp end sub",
        ),
        (r"W^{\bot\bot}", "cap W superscript perp perp"),
        (r"0.\overline{36} + .\dot{3}", "0 point 36 bar plus point 3 dot"),
        (
            r"\left(\begin{array}{c|c} A & B \\ \hline 0 & D \end{array}\right)",
            "the 2 by 2 matrix; row 1: cap A, vertical line, cap B; horizontal line; row 2: 0,"
            " vertical line, cap D; end matrix",
        ),
        (
            r"\sum_k |a_k|^2 r",
            "the sum over k of the absolute value of a sub k end sub end absolute value squared r",
        ),
        # vectors, and a slash that is notation
        (
            r"(2\hat{\imath} + \hat{k}) \times 3\hat{\jmath}",
            "open parenthesis 2 i hat plus k hat close parenthesis cross 3 j hat",
        ),
        (r"5 \times 10^3 \hat{x}", "5 times 10 cubed x hat"),
        (  # all of it in bold, its numbers too: no vectors
            r"\mathbf{N \times 2p}",
            "bold cap N times bold 2 bold p",
        ),
        (
            r"\mathbf{A \times B} = \mathbf{3k}",
            "bold cap A cross bold cap B equals bold 3 bold k",
        ),
        (
            r"\overleftarrow{\slashed{\partial}} + \not p^2 + \cancel{x}",
            "slashed partial with left arrow above plus slashed p squared plus crossed out x end"
            " enclosure",
        ),
        (
            r"\gamma^1 \gamma^{2\dagger}",
            "gamma superscript 1 end superscript gamma superscript 2 dagger end superscript",
        ),
        # genotypes, alleles, minutes and fraction signs
        (
            r"\mathrm{BB} + \mathrm{Bb} + \mathrm{mM} + \mathrm{AB}",
            "cap B cap B plus cap B b plus m M plus A B",
        ),
        (r"P_1V_1^n", "cap P sub 1 end sub cap V sub 1 end sub to the power n"),
        (r"V_1^{n-1}", "cap V sub 1 end sub to the power n minus 1 end power"),
        (r"w \nVdash p", "w does not force p"),
        (r"X^N X^n", "cap X superscript cap N end superscript cap X superscript n"),
        (
            r"\mathrm{\mu M\ min^{-1}} + x_{\min}",
            "micromolar per minute plus x sub minimum",
        ),
        (r"½ V", "one half cap V"),
        # columns of an aligned row, and a function of values set one below the other
        (
            r"\begin{aligned} x &+ 2y &- z &= 3, & w &= 1 & (1) \end{aligned}",
            "x plus 2 y minus z equals 3 comma w equals 1, open parenthesis 1 close parenthesis",
        ),
        (
            r"\min \begin{cases} a + 1 \\ b \end{cases}",
            "minimum of the values, row 1: a plus 1; row 2: b; end values",
        ),
        (
            r"\left\{ \begin{array}{l} x = 1 \\ y = 2 \end{array} \right.",
            "system: row 1: x equals 1; row 2: y equals 2; end system",
        ),
        # a rule of inference is no quotient, and its label no power
        (
            r"\frac{\dfrac{[\varphi \wedge \psi]^1}{\varphi} \quad \varphi \to \chi}{\chi}",
            "the inference from the inference from open bracket phi and psi close bracket"
            " superscript 1 end superscript, infer phi end inference, phi right arrow chi, infer"
            " chi end inference",
        ),
        (
            r"\frac{P(\neg A)}{[a + b]^2}",
            "the fraction cap P open parenthesis not cap A close parenthesis over open bracket a"
            " plus b close bracket squared end fraction",
        ),
        (
            r"\frac{|\neg D|}{|T|}",
            "the fraction vertical bar not cap D vertical bar over vertical bar cap T vertical bar"
            " end fraction",
        ),
        (r"\frac{y}{h \to 0}", "the fraction y over h right arrow 0 end fraction"),
        ("A° + E° = 90°", "cap A degrees plus cap E degrees equals 90 degrees"),
        (r"G^\circ = 45^\circ", "cap G degrees equals 45 degrees"),
        # words that a listener would take for something else
        (r"\dot{x}\hat{\imath}", "x dot times i hat"),
        (r"\omega\hat{k} \times -r\hat{\imath}", "omega k hat cross minus r i hat"),
        (r"\Box\Gamma \Rightarrow \Box\varphi", "box cap gamma double right arrow box phi"),
        (r"3 + \square = 5", "3 plus square equals 5"),
        (r"R \simeq 350\ \text{km}", "cap R approximately equals 350 kilometers"),
        (
            r"\Delta S = -,\ \Delta H = +",
            "cap delta cap S equals negative comma cap delta cap H equals positive",
        ),
        (r"[j_*/N, x]", "open bracket j sub star end sub slash cap N comma x close bracket"),
        (r"\langle a|\phi^b\rangle - E", "bra a ket phi superscript b end ket minus cap E"),
        (
            r"(368\ \text{atm}\text{X}760)",
            "open parenthesis 368 atmospheres times 760 close parenthesis",
        ),
        (
            r"S^{-1}x = S^{-1}(a + b)",
            "cap S to the power minus 1 end power x equals cap S to the power minus 1 end power"
            " open parenthesis a plus b close parenthesis",
        ),
        (r"2s^3 + 3s^2 + 4s", "2 s cubed plus 3 s squared plus 4 s"),
        (
            r"0.45\ \text{m}^3\,\text{m}^{-3}",
            "0.45 meters cubed per meter cubed",
        ),
        (r"M L T^{-2}", "cap M cap L cap T to the power minus 2"),
        (
            r"\text{M T}^{-2}\,\text{K}^{-1}",
            "M T to the power minus 2 end power cap K to the power minus 1",
        ),
        (r"\langle\phi \mid \psi\rangle", "bra phi ket psi"),
        (r"1s^2, 2s^2", "1 s 2 comma 2 s 2"),
        (
            r"\langle S \mid R\rangle",
            "open angle bracket cap S vertical bar cap R close angle bracket",
        ),
        (r"\Box\Box p", "box box p"),
    ],
)
def test_speech_rules(latex, expected):
    assert say(latex) == expected


def test_a_spaced_factorial_an_author_wrote_is_never_not_equal():
    """The space in `n != 6` means nothing in a source file; the decision's proposal keeps the
    factorial, and so does a reviewer's edit that starts from it."""
    element = Element(id="p1-e1", kind=Kind.EQUATION, page=1, order=0, bbox=(0, 0, 1, 1))
    fix, _failed = equation_fix(element, "n != 6", "", True, "inline")
    assert fix.equation is not None
    assert fix.equation.speech == "n factorial equals 6"
    assert say(fix.equation.latex + "a") == "n factorial equals 6 a"


_ENDS = r"(?: end (?:power|sub|root|fraction|absolute value|norm|enclosure|quantity|bar))+$"


def test_two_different_formulas_are_not_said_alike():
    # an invisible times parts two units: "m s", not "ms"
    a, b = say(TIMES_UNITS), say(ONE_UNIT)
    # alike, or alike up to the "end ..." words that close the last scopes
    assert re.sub(_ENDS, "", a) != re.sub(_ENDS, "", b)


@pytest.mark.parametrize(
    "bad",
    [
        "not xml <",
        f'<!DOCTYPE m [<!ENTITY x "secret">]><math {NS}><mi>&x;</mi></math>',
        f"<math {NS}>" + "<mrow>" * 100 + "</mrow>" * 100 + "</math>",
    ],
)
def test_unreadable_input_raises_content_free_error(bad):
    with pytest.raises(SpeechError) as exc:
        mathml_to_speech(bad)
    assert "secret" not in str(exc.value) and "<" not in str(exc.value)


def test_a_stored_reading_from_older_rules_is_made_again_unless_a_person_wrote_it():
    from readablestem.core.types import EquationFix
    from readablestem.pipeline.speech import SPEECH_VERSION, reading_for

    mathml = safe_latex_to_mathml("K = 2")

    def stored(version: int) -> EquationFix:
        return EquationFix(
            latex="K = 2", mathml=mathml, speech="capital K equals 2", speech_version=version
        )

    assert reading_for(stored(0)) == "cap K equals 2"  # written before rules had a version
    assert (
        reading_for(stored(SPEECH_VERSION)) == "capital K equals 2"
    )  # the rules in force wrote it
    assert reading_for(stored(-1)) == "capital K equals 2"  # a person wrote it: never replaced


def test_tables_deep_inside_each_other_are_read() -> None:
    """Each table decides how its rows are said by the words of its cells. Said again to read
    them, the cells took 2.9 times as long for each table inside another: minutes for these."""
    latex, words = "x", "x"
    for _ in range(14):
        rows = rf"1 & {latex} \\ 0 & \text{{otherwise}}"
        latex = rf"\left\{{\begin{{array}}{{ll}} {rows} \end{{array}}\right."
        condition = f"if {words}" if words.startswith("cases") else words
        words = f"cases: case 1: 1, {condition}; case 2: 0, otherwise; end cases"
    assert say(latex) == words

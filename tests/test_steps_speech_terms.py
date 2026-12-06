"""Speech for matrices, cases, nuclide notation and unit tokens (T2-23), with the exact
expected strings. The rules are in `pipeline.speech`, `speech_nuclides` and `speech_units`."""

from __future__ import annotations

import pytest

from readablestem.pipeline.speech import mathml_to_speech
from readablestem.pipeline.speech_units import unit_words
from readablestem.pipeline.validate import safe_latex_to_mathml

NS = 'xmlns="http://www.w3.org/1998/Math/MathML"'


def say(latex: str) -> str:
    """The speech of LaTeX, or of MathML given as it is."""
    return mathml_to_speech(latex if latex.startswith("<math") else safe_latex_to_mathml(latex))


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (
            r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}",
            "the 2 by 2 matrix; row 1: 1, 2; row 2: 3, 4; end matrix",
        ),
        (
            r"\begin{pmatrix} a & b & c \\ d & e & f \end{pmatrix}",
            "the 2 by 3 matrix; row 1: a, b, c; row 2: d, e, f; end matrix",
        ),
        (
            r"\begin{bmatrix} 1 \\ 2 \\ 3 \end{bmatrix}",
            "the 3 by 1 column matrix; row 1: 1; row 2: 2; row 3: 3; end matrix",
        ),
        (
            r"\begin{bmatrix} 1 & 2 & 3 \end{bmatrix}",
            "the 1 by 3 row matrix; row 1: 1, 2, 3; end matrix",
        ),
        (
            r"A = \begin{pmatrix} 1 & 0 \\ 0 & 1 \end{pmatrix}",
            "cap A equals the 2 by 2 matrix; row 1: 1, 0; row 2: 0, 1; end matrix",
        ),
        (
            r"\begin{vmatrix} a & b \\ c & d \end{vmatrix} = -2",
            "the 2 by 2 determinant; row 1: a, b; row 2: c, d; end determinant equals minus 2",
        ),
        (
            r"\left(\begin{array}{c} x \\ y \end{array}\right)",
            "the 2 by 1 column matrix; row 1: x; row 2: y; end matrix",
        ),
        # an empty cell is said, as a screen reader's own math speech says it
        (
            r"\begin{pmatrix} a & \\ & d \end{pmatrix}",
            "the 2 by 2 matrix; row 1: a, blank; row 2: blank, d; end matrix",
        ),
        # a cell the writer left empty is an entry wherever it is: a lone column, a row, a
        # determinant, braces, a table with no fence
        (
            r"\begin{pmatrix} 1 \\ \\ 3 \end{pmatrix}",
            "the 3 by 1 column matrix; row 1: 1; row 2: blank; row 3: 3; end matrix",
        ),
        # a trailing `&` is read as typed, never guessed away: its column is said blank, and
        # bars round a table that is not square make a matrix
        (
            r"\begin{pmatrix} 1 & \\ 0 & \end{pmatrix}",
            "the 2 by 2 matrix; row 1: 1, blank; row 2: 0, blank; end matrix",
        ),
        (
            r"\begin{pmatrix} 1 & 2 & \\ 3 & 4 & \end{pmatrix}",
            "the 2 by 3 matrix; row 1: 1, 2, blank; row 2: 3, 4, blank; end matrix",
        ),
        (
            r"\begin{vmatrix} a & \\ b & \end{vmatrix}",
            "the 2 by 2 determinant; row 1: a, blank; row 2: b, blank; end determinant",
        ),
        (
            r"\begin{vmatrix} a & b \\ c & \end{vmatrix}",
            "the 2 by 2 determinant; row 1: a, b; row 2: c, blank; end determinant",
        ),
        (
            r"\begin{vmatrix} 1 & 2 & 3 \\ 4 & 5 & 6 \end{vmatrix}",
            "the 2 by 3 matrix; row 1: 1, 2, 3; row 2: 4, 5, 6; end matrix",
        ),
        (
            r"\begin{vmatrix} 1 & 2 & \\ 3 & 4 & \end{vmatrix}",
            "the 2 by 3 matrix; row 1: 1, 2, blank; row 2: 3, 4, blank; end matrix",
        ),
        # an empty line of an aligned environment, or of a one-column array that is not fenced,
        # is spacing; in a vector it is an entry
        (r"\begin{gathered} a \\ \\ b \end{gathered}", "row 1: a; row 2: b"),
        (r"\begin{array}{c} a \\ \\ b \end{array}", "row 1: a; row 2: b"),
        (
            r"\left(\begin{array}{r} 1 \\ \\ 3 \end{array}\right)",
            "the 3 by 1 column matrix; row 1: 1; row 2: blank; row 3: 3; end matrix",
        ),
        # a ruled or value table says its cells, not its lines; row spacing is not said
        (
            r"\begin{array}{c|c} x & y \\ \hline 1 & 2 \end{array}",
            "row 1: x, y; row 2: 1, 2",
        ),
        (r"a \\[2pt] b", "a b"),
        # a cell that spans columns is one cell
        (r"\begin{array}{cc} \multicolumn{2}{c}{x} \\ a & b \end{array}", "row 1: x; row 2: a, b"),
        (
            r"\begin{Bmatrix} 1 & 2 \\ 3 & 4 \end{Bmatrix}",
            "the 2 by 2 matrix; row 1: 1, 2; row 2: 3, 4; end matrix",
        ),
        (r"\begin{matrix} 1 & & 3 \end{matrix}", "1, blank, 3"),
        # the bar of an augmented matrix is said where the column changes
        (
            r"\left[\begin{array}{cc|c} 1 & 0 & 5 \\ 0 & 1 & 6 \end{array}\right]",
            "the 2 by 3 augmented matrix; row 1: 1, 0, vertical line, 5; "
            "row 2: 0, 1, vertical line, 6; end matrix",
        ),
        # a column or a row of empty cells is layout spacing (a book's MathML puts one column after
        # every entry): not said, not counted
        (
            f"<math {NS}><mo>(</mo><mtable>"
            "<mtr><mtd><mn>1</mn></mtd><mtd/><mtd><mn>2</mn></mtd><mtd/></mtr>"
            "<mtr><mtd/><mtd/><mtd/><mtd/></mtr>"
            "<mtr><mtd><mn>3</mn></mtd><mtd/><mtd/><mtd/></mtr>"
            "</mtable><mo>)</mo></math>",
            "the 2 by 2 matrix; row 1: 1, 2; row 2: 3, blank; end matrix",
        ),
        # a fenced single cell is not a matrix
        (r"\begin{pmatrix} a \end{pmatrix}", "open parenthesis a close parenthesis"),
    ],
)
def test_matrices_read_with_their_size(latex, expected):
    assert say(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (
            r"f(x) = \begin{cases} x^2 & x > 0 \\ 0 & \text{otherwise} \end{cases}",
            "f open parenthesis x close parenthesis equals cases: case 1: x squared, "
            "if x greater than 0; case 2: 0, otherwise; end cases",
        ),
        (
            r"|x| = \begin{cases} x & \text{if } x \geq 0 \\ -x & \text{if } x < 0 \end{cases}",
            "the absolute value of x equals cases: case 1: x, if x greater than or equal "
            "to 0; case 2: minus x, if x less than 0; end cases",
        ),
        # the environment the author wrote decides, not the signs in the cells: a condition that
        # is a congruence, a word or a divisibility is still a condition
        (
            r"f(n)=\begin{cases}n/2 & n\equiv 0\pmod 2\\3n+1 & n\equiv 1\pmod 2\end{cases}",
            "f open parenthesis n close parenthesis equals cases: case 1: n divided by 2, "
            "if n is equivalent to 0 open parenthesis mod 2 close parenthesis; case 2: "
            "3 n plus 1, if n is equivalent to 1 open parenthesis mod 2 close parenthesis; "
            "end cases",
        ),
        (
            r"\begin{cases}1 & p\mid n\\0 & p\nmid n\end{cases}",
            "cases: case 1: 1, if p divides n; case 2: 0, if p does not divide n; end cases",
        ),
        # a brace drawn round a table: a value and a stated condition in each row is cases, rows
        # of equations a system, plain values a matrix, and anything else read as written
        (
            r"\left\{\begin{array}{ll}x^2 & x>0\\0 & x\le 0\end{array}\right.",
            "cases: case 1: x squared, if x greater than 0; case 2: 0, if x less than or equal "
            "to 0; end cases",
        ),
        # a value is anything with no relation and no condition word: `|x|`, a text
        (
            r"\left\{\begin{array}{ll}|x| & x\le 0\\\text{no service} & \text{otherwise}"
            r"\end{array}\right.",
            "cases: case 1: the absolute value of x, if x less than or equal to 0; "
            "case 2: no service, otherwise; end cases",
        ),
        # "if" only before a condition: a cell that starts with a relation goes on with the value
        (
            r"\left\{\begin{array}{ll}x_1&\in A\\x_2&\in B\end{array}\right.",
            "cases: case 1: x sub 1 is an element of cap A; case 2: x sub 2 is an element of "
            "cap B; end cases",
        ),
        # the author's `cases` of two plain values is cases, with no "if"
        (
            r"\begin{cases}1&2\\3&4\end{cases}",
            "cases: case 1: 1, 2; case 2: 3, 4; end cases",
        ),
        (
            r"\left\{\begin{array}{ll}2x+3y=5&(1)\\x-y=0&(2)\end{array}\right.",
            "brace, row 1: 2 x plus 3 y equals 5, open parenthesis 1 close parenthesis; "
            "row 2: x minus y equals 0, open parenthesis 2 close parenthesis",
        ),
        (
            r"\left\{\begin{aligned}x+y&=1\\x-y&=0\end{aligned}\right.",
            "row 1: x plus y equals 1; row 2: x minus y equals 0",
        ),
        (
            r"\left\{\begin{matrix}1&2\\3&4\end{matrix}\right.",
            "the 2 by 2 matrix; row 1: 1, 2; row 2: 3, 4; end matrix",
        ),
    ],
)
def test_cases_read_as_a_piecewise_definition(latex, expected):
    assert say(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"{}^{14}_{6}\mathrm{C}", "carbon 14, atomic number 6"),
        (r"{}^{235}_{92}\mathrm{U}", "uranium 235, atomic number 92"),
        (r"{}^{4}_{2}\mathrm{He}", "helium 4, atomic number 2"),
        (r"{}^{238}\mathrm{U}", "uranium 238"),
        (
            r"{}^{14}_{7}\mathrm{N} + {}^{4}_{2}\mathrm{He} \to {}^{17}_{8}\mathrm{O} "
            r"+ {}^{1}_{1}\mathrm{p}",
            "nitrogen 14, atomic number 7 plus helium 4, atomic number 2 reacts to form oxygen 17, "
            "atomic number 8 plus proton, mass number 1, atomic number 1",
        ),
        (r"{}^{1}_{0}n", "neutron, mass number 1, atomic number 0"),
        (r"{}^{0}_{-1}e", "electron, mass number 0, atomic number minus 1"),
        (r"{}^{0}_{+1}e", "positron, mass number 0, atomic number plus 1"),
        (r"{}^{4}_{2}\alpha", "alpha particle, mass number 4, atomic number 2"),
        # not an element or a particle: the scripts before the symbol, as written
        (r"{}^{a}_{b}X", "superscript a subscript b cap X"),
    ],
)
def test_nuclide_notation_reads_as_the_element(latex, expected):
    assert say(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"5\,\text{m/s}", "5 meters per second"),
        (r"1\,\text{m}", "1 meter"),
        (r"9.8\ \mathrm{m/s^2}", "9.8 meters per second squared"),
        (r"v = 3\ \mathrm{kg\cdot m/s}", "v equals 3 kilogram meters per second"),
        (r"2\,\text{kg}", "2 kilograms"),
        (r"12\,\text{mm}", "12 millimeters"),
        (r"50\,\text{Hz}", "50 hertz"),
        (r"300\,\text{K}", "300 kelvin"),
        (r"300\text{ K}", "300 kelvin"),
        (r"9.8\,\mathrm{N/kg}", "9.8 newtons per kilogram"),
        (r"3.0\,\mathrm{N\cdot m}", "3.0 newton meters"),
        # a unit then the substance it measures: not a product of two units
        (r"12.01\,\mathrm{g\,C}", "12.01 grams C"),
        # two letters that happen to be a prefix and a unit are not a unit (pH, an acronym)
        (r"\Delta\,\mathrm{pH}=0.5", "cap delta p H equals 0.5"),
        # but after a number a capital prefix and a one-letter unit is the unit
        (r"500\,\mathrm{MW}", "500 megawatts"),
        # the list is closed: an economics acronym (marginal revenue, marginal cost) is no unit
        (r"\text{MR}=2\text{MC}", "MR equals 2 MC"),
        (r"101\,\text{kPa}", "101 kilopascals"),
        (r"3\times10^8\,\text{m/s}", "3 times 10 to the power 8 end power meters per second"),
        (r"5\,\mathrm{J/(kg\cdot K)}", "5 joules per kilogram kelvin"),
        (r"25^\circ\mathrm{C}", "25 degrees Celsius"),
        (r"25\,\text{°C}", "25 degrees Celsius"),
        (r"30^\circ", "30 degrees"),
        (r"\frac{150\ \text{km}}{3\ \text{h}}", "150 kilometers over 3 hours"),
        # upright single letters (kept upright by the converter), and letters chemistry also uses
        (r"2\,\mathrm{h}", "2 hours"),
        (r"2\,\mathrm{s}", "2 seconds"),
        (r"2\,\mathrm{Pa}", "2 pascals"),
        # a token that is an element and a unit: the unit when spaced, the element when tight
        (r"2\,\mathrm{C}", "2 coulombs"),
        (r"n\,\mathrm{mol}", "n moles"),
        # after a variable one upright letter is a letter (the Faraday constant), not a unit
        (r"-n\,\mathrm{F}\,E", "minus n cap F cap E"),
        (r"2\pi\,\mathrm{rad}", "2 pi radians"),
        (r"\frac{2\,\mathrm{m}}{\mathrm{s}}", "2 meters per second"),
        (
            r"5\,\mathrm{min}\,(\text{approx})",
            "5 minutes open parenthesis approx close parenthesis",
        ),
        (r"2\,\mathrm{eV}", "2 electron volts"),
        # a space between two units is a product
        (r"2\,\mathrm{kg\,m/s^2}", "2 kilogram meters per second squared"),
        # not units: a variable, a differential, an ambiguous division, a word
        (r"2 m", "2 m"),
        (r"2x", "2 x"),
        (r"2\mathrm{d}x", "2 d x"),
        (r"5\,\mathrm{J/kg\ K}", "5 joules per kilogram K"),
        (r"3\ \text{apples}", "3 apples"),
    ],
)
def test_units_after_a_number_read_as_unit_names(latex, expected):
    assert say(latex) == expected


@pytest.mark.parametrize(
    ("text", "count", "expected"),
    [
        ("m", "1", "meter"),
        ("m", "2", "meters"),
        ("ft", "3", "feet"),
        ("m*s", "2", "meter seconds"),
        ("s^-1", "5", "per second"),
        ("m^3", "2", "meters cubed"),
        ("kg*m/s^2", "1", "kilogram meter per second squared"),
        ("W/(m^2*K)", "4", "watts per meter squared kelvin"),
        ("m/s/s", "2", None),
        ("MW", "500", "megawatts"),  # an acronym after a variable (count ""), a unit after a number
        ("MW", "", None),
        ("MC", "2", None),
        ("MHz", "2", "megahertz"),  # hertz and siemens are their own plural, prefixed or not
        ("xyz", "2", None),
        ("", "2", None),
        ("m/", "2", None),
    ],
)
def test_unit_words(text, count, expected):
    assert unit_words(text, count) == expected

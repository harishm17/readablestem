# ruff: noqa: RUF001
"""The shape fixes for all maths (`pipeline.mathml_shape`) and the consumers of the shaped
MathML: the product's own speech, the scorers and the HTML writer."""

from __future__ import annotations

import unicodedata
import xml.etree.ElementTree as ET

import pytest

from readablestem.pipeline.chem import ce_to_latex
from readablestem.pipeline.speech import mathml_to_speech
from readablestem.pipeline.validate import LatexConversionError, check_mathml, safe_latex_to_mathml

RING = "∘"
DEGREE = "°"


def convert(latex: str, display: str = "inline") -> str:
    return safe_latex_to_mathml(latex, display)  # type: ignore[arg-type]


def tokens(mathml: str) -> list[str]:
    return [n.text or "" for n in ET.fromstring(mathml).iter() if len(n) == 0]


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
            "a vector set right is entries, not rows",
            r"\left(\begin{array}{r} 1 \\ \\ 3 \end{array}\right)",
            lambda m: _marked(m) == [False] and m.count("data-typed-empty") == 1,
        ),
        (
            "an empty line of gathered is spacing",
            r"\begin{gathered} a \\ \\ b \end{gathered}",
            lambda m: _marked(m) == [True] and "data-typed-empty" not in m,
        ),
        (
            "the space after a row break is not content",
            r"a \\[2pt] b",
            lambda m: "2pt" not in m and "[" not in m,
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
    assert [n.text for n in _nodes(convert(r"\mathrm{ran}"), "mi")] == ["ran"]  # one word, no name
    assert [n.text for n in _nodes(convert(r"Pr = 2"), "mi")] == ["P", "r"]  # the Prandtl number
    assert [n.text for n in _nodes(convert(r"ln = 6"), "mi")] == ["l", "n"]  # may be a product
    assert "natural log" in speech(r"\mathrm{ln} x")


def test_a_function_after_a_number_is_not_read_as_a_unit() -> None:
    # a name the markup made an operator and applied to an argument is a function; a unit
    # written as a unit (letters, text) is still a unit
    for latex in (r"2\min(a,b)", r"2\operatorname{min}(a,b)", r"x = 2\min\{a,b\}"):
        assert "minimum" in speech(latex) and "minutes" not in speech(latex), latex
        assert "\u2061" in convert(latex)  # the function application, where the argument starts
    # an upright or italic name from TeX's list is one too, when a group opens after it: a
    # bracket, a `\left` group, a bar, whichever way the markup writes it
    for latex in (
        r"2\mathrm{min}(a,b)",
        r"2\mathit{min}(a,b)",
        r"2\mathrm{min}\left(a,b\right)",
        r"2\mathrm{min}\left\{a,b\right\}",
        r"2\min\left(a,b\right)",
        r"2\min|x|",
        r"2\mathrm{min}|x|",
        r"2\mathrm{min}\|x\|",
        r"2\mathrm{min}^2(x)",
    ):
        assert "minute" not in speech(latex), latex
    assert "\u2061" in convert(r"2\mathrm{min}(a,b)")
    assert speech(r"5\,\mathrm{min}") == speech(r"5\,\text{min}") == "5 minutes"
    # the decision is made on the MathML as given: MathML with no function application (stored
    # before the normal form wrote one, a table's, a book's) reads as the page does
    wrap = '<math xmlns="http://www.w3.org/1998/Math/MathML"><mrow>{}</mrow></math>'
    group = "<mo>(</mo><mi>a</mi><mo>,</mo><mi>b</mi><mo>)</mo>"
    for name in ("<mo>min</mo>", "<mrow><mo>min</mo></mrow>", "<mi>min</mi>"):
        said = mathml_to_speech(wrap.format(f"<mn>2</mn>{name}{group}"))
        assert said.startswith("2 minimum") and "minutes" not in said, name
    left = f"<mrow>{group}</mrow>"
    assert mathml_to_speech(wrap.format(f"<mn>2</mn><mi>min</mi>{left}")).startswith("2 minimum")
    assert mathml_to_speech(wrap.format("<mn>5</mn><mi>min</mi>")) == "5 minutes"
    # a coefficient before a function that is also an element (Pr) is not a chemistry coefficient
    assert "," not in speech(r"2\Pr_x f") and "," not in speech(r"2\max_x f")
    assert speech(r"\Pr_x f").startswith("probability sub x")  # the name under a script is applied
    assert speech(r"3\,\mathrm{mol}") == "3 moles"
    # `Pr` before a bracketed formula with a count is the element, on the page and in the speech
    assert "\u2061" not in convert(r"\mathrm{Pr}(\mathrm{NO}_3)_3")
    assert speech(r"\mathrm{Pr}(\mathrm{NO}_3)_3").startswith("P r open")
    # a name followed by a space before its group is what its letters say
    assert speech(r"5\,\mathrm{min}\,(\text{approx})").startswith("5 minutes")
    # the stored shape (one upright `mi` per letter) reads as the page's one token does
    stored = wrap.format(
        '<mi mathvariant="normal">h</mi><mi mathvariant="normal">o</mi>'
        '<mi mathvariant="normal">m</mi><mo>(</mo><mi>x</mi><mo>)</mo>'
    )
    assert mathml_to_speech(stored) == speech(r"\mathrm{hom}(x)")
    # a name inside a chemical formula is an element symbol, never a function
    for formula in (r"Pr(s) + O2(g) -> Pr2O3(s)", r"Pr2O3(s)"):
        assert "probability" not in mathml_to_speech(convert(ce_to_latex(formula)))
    assert speech(r"\Pr(A)").startswith("probability")
    # a name the markup writes as an operator is a function unless the row has chemistry evidence
    # other than the name: a state symbol after it, or the name twice, is not
    assert "\u2061" in convert(r"\operatorname{Re}(s) > 0")
    assert speech(r"\operatorname{Re}(s) > 0").startswith("Re open parenthesis s")
    assert "solid" not in speech(r"\mathrm{Re}(s) > 0") + speech(r"\text{Re}(s) > 0")
    assert speech(r"\Pr(A)+\Pr(B)").count("probability") == 2
    assert convert(r"\Pr(A)+\Pr(B)").count("\u2061") == 2


@pytest.mark.parametrize(
    ("latex", "word"),
    [
        (r"\operatorname{Cov}(X,Y)", "Cov"),
        (r"\operatorname{rref}(A)", "rref"),
        (r"\operatorname{NFAtoGNFA}(M)", "NFAtoGNFA"),
        (r"T_{\text{eff}}", "eff"),
        (r"\det(A)", "det"),  # TeX's own function commands are the same token
        (r"\operatorname*{arg\,max}_x f(x)", "argmax"),  # a star, a spacing command
        (r"\operatorname{arg\;max}_x f(x)", "argmax"),
        (r"\operatorname{SHA-256}(m)", "SHA-256"),  # a hyphen, digits
        (r"\operatorname{NFA-to-GNFA}(M)", "NFA-to-GNFA"),
        (r"\operatorname{\mathbf{rref}}(A)", "rref"),  # a font inside, or round, the name
        (r"\mathbf{\operatorname{rref}}(A)", "rref"),
        (r"\boldsymbol{\operatorname{rref}}(A)", "rref"),
        (r"\\\operatorname{rank}A", "rank"),  # an odd run of backslashes ends in the command
        (r"\text{zqnmza} + \operatorname{Cov}(X)", "Cov"),  # a word in text stays as written
    ],
)
def test_a_name_the_reading_marks_is_one_token_and_is_spoken_as_a_word(
    latex: str, word: str
) -> None:
    mathml = convert(latex)
    # one identifier (a word or label: one `mtext`), never an `mo`
    assert word in [n.text for tag in ("mi", "mtext") for n in _nodes(mathml, tag)]
    assert not [c for c in check_mathml(mathml) if not c.passed]  # no empty token is left
    assert f" {word}" in f" {speech(latex)}" and " ".join(word) not in speech(latex)
    assert "times" not in speech(latex)


@pytest.mark.parametrize(
    ("latex", "left_alone"),
    [
        (r"\\operatorname{rank}", "operatornamerank"),  # `\\` is a line break, not the command
        (r"\text{zqnmza} + \operatorname{Cov}(X)", "zqnmza"),
        (r"\verb|\operatorname{x}| + \operatorname{tr}A", r"\operatorname{x}"),
        (r"\text{use \operatorname{rank}} A", r"\operatorname{rank"),  # text ends at the first `}`
        (r"\text{\arg} + \arg x", r"\arg"),  # `\arg` and `\textbf{F}` are not rewritten in text
        (r"\text{\textbf{F}} + m\textbf{a}", r"\textbf{F"),
    ],
)
def test_the_name_pass_reads_a_command_only_where_the_converter_does(
    latex: str, left_alone: str
) -> None:
    out = convert(latex)
    assert left_alone in "".join(tokens(out)) or left_alone in " ".join(tokens(out))
    assert "qzxjkvwq" not in out  # no placeholder ever reaches a reader


@pytest.mark.parametrize(
    "latex", [r"\text{qzxjkvwqa} + \operatorname{Cov}(X)", r"\operatorname{qzxjkvwqa}"]
)
def test_a_placeholder_that_cannot_be_told_from_the_input_is_an_error_not_a_reading(
    latex: str,
) -> None:
    with pytest.raises(LatexConversionError, match="not written back"):
        convert(latex)


def test_a_font_marks_nothing_and_upright_pr_is_the_probability() -> None:
    # a font command marks nothing: its letters stay letters (TeX does not say they are a name)
    assert speech(r"\mathrm{dx}") == "d x" and "bold x" in speech(r"\mathbf{LUx}")
    # an upright token is one token on the page; a voice says it as a word only when it is a known
    # word (a function name, a unit, a word of syllables), otherwise its letters, capitals as
    # capitals, so the two sides of `AB = BC` read alike and the chemistry grouping never splits it
    assert speech(r"\mathrm{AB} = \mathrm{BC}") == "A B equals B C"
    assert speech(r"\mathrm{pH}") == "p H" and speech(r"K_a=[\mathrm{HA}]").endswith(
        "H A close bracket"
    )
    assert speech(r"\mathrm{rank}(A)").startswith("rank open") and speech(r"\mathrm{Hz}") == "Hz"
    assert [n.text for n in _nodes(convert(r"\mathrm{NFAtoGNFA}"), "mi")] == ["NFAtoGNFA"]
    # the page and the speech join an italic name alike: `\mathit{min}` is one token and a function
    assert [n.text for n in _nodes(convert(r"\mathit{min}(a,b)"), "mi")][:1] == ["min"]
    assert "\u2061" in convert(r"\mathit{min}(a,b)")
    # upright `Pr` is the probability however it is written; an italic `Pr` stays two letters
    for latex in (r"\Pr[A]", r"\operatorname{Pr}[A]", r"\mathrm{Pr}[A]", r"\mathrm{Pr}(A\mid B)"):
        assert speech(latex).startswith("probability open"), latex
    assert [n.text for n in _nodes(convert(r"\operatorname{Pr}[A]"), "mi")] == ["Pr", "A"]


def test_mathml_stored_before_the_rules_is_written_in_the_normal_form_on_the_page() -> None:
    from readablestem.pipeline.safe_html import sanitize_mathml

    old = (
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><mrow><mi>s</mi><mo>⁢</mo><mi>i</mi>'
        '<mo>⁢</mo><mi>n</mi></mrow><mn mathvariant="bold">3</mn><mn>𝟏𝟎</mn>'
        '<mo mathvariant="bold">⋅</mo><msup><mi>f</mi><mi>′</mi></msup>'
        "<mo>max</mo><mo>(</mo><mi>x</mi><mo>)</mo>"
        "<mo>Cov</mo><mo>T</mo><mo>d</mo><mo>mod</mo><mo>iff</mo></math>"
    )
    page = sanitize_mathml(old, display="inline")
    assert page is not None
    assert "<mi>sin</mi>" in page and "𝟏" not in page and 'mathvariant="bold"' not in page
    assert "<mo>′</mo>" in page
    # a name of several letters written as an `mo` is an `mi`; one letter and a word that joins
    # two things (`mod`, `iff`) stay operators
    assert "<mi>Cov</mi>" in page and "<mo>T</mo><mo>d</mo><mo>mod</mo><mo>iff</mo>" in page
    # a name that opens an argument carries the function application, once
    assert "<mi>max</mi><mo>\u2061</mo><mo>(</mo>" in page and page.count("\u2061") == 1
    assert sanitize_mathml(page, display="inline") == page  # writing it again changes nothing
    # a book's table, with no record from the converter, is the rows of one equation when a cell
    # starts with a relation, though the book wraps every cell in a row
    book = (
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><mtable>'
        "<mtr><mtd><mrow><mi>x</mi></mrow></mtd><mtd><mrow><mo>=</mo><mn>1</mn></mrow></mtd></mtr>"
        "<mtr><mtd></mtd><mtd><mrow><mo>=</mo><mn>2</mn></mrow></mtd></mtr></mtable></math>"
    )
    assert mathml_to_speech(book) == "row 1: x equals 1; row 2: equals 2"
    # a `semantics` wrapper (which the page drops) does not change what the page says it is
    wrapped = book.replace("<mtable>", "<semantics><mtable>").replace(
        "</mtable>", "</mtable></semantics>"
    )
    page = sanitize_mathml(wrapped, display="block")
    assert page is not None and 'data-aligned-rows="true"' in page
    assert sanitize_mathml(page, display="block") == page


# --------------------------------------------------------------------------- the degree sign


@pytest.mark.parametrize(
    "latex", [r"30^\circ", r"\theta = 90^{\circ}", r"E^\circ_\text{cell}", r"x^\circ + y^{\circ}"]
)
def test_a_ring_raised_on_a_symbol_is_the_degree_sign(latex: str) -> None:
    out = tokens(convert(latex))
    assert DEGREE in out and RING not in out


def test_the_product_speech_says_degrees_and_composed_with() -> None:
    assert speech(r"\theta = 30^\circ").endswith("30 degrees")
    assert "composed with" in speech(r"f \circ g")


@pytest.mark.parametrize(
    "latex",
    [
        r"\left. x \right|_0",  # the null delimiter of `\left.`: the rule every size follows
        r"\Big. x \Big|_0",
        r"\bigl. x \bigr|_0",
        r"\Bigl. x \Bigr.",
        r"\left\{ x \middle. y \right.",
    ],
)
def test_a_null_delimiter_of_any_size_draws_and_says_nothing(latex: str) -> None:
    out = convert(latex)
    assert "." not in tokens(out) and "period" not in speech(latex)
    assert not [c for c in check_mathml(out, latex) if not c.passed]
    assert "." in tokens(convert(r"x. \Big| y"))  # a period the reader wrote stays


# ------------------------------------------------------------------- overline and underline


# ----------------------------------------------------------------------------- labelled arrows


def test_a_labelled_arrow_is_an_arrow_with_its_label_and_nothing_around_them() -> None:
    root = ET.fromstring(convert(r"x \xrightarrow{f} y"))
    (over,) = [n for n in root.iter() if n.tag.endswith("mover")]
    assert [c.tag.rsplit("}", 1)[-1] for c in over] == ["mo", "mi"]
    assert not [n for n in root.iter() if n.tag.endswith(("mpadded", "mstyle", "mspace"))]
    assert not [c for c in check_mathml(convert(r"x \xrightarrow{f} y")) if not c.passed]


def test_a_labelled_arrow_still_reads_with_its_label_in_the_product_speech() -> None:
    assert "with heat" in mathml_to_speech(convert(ce_to_latex("CaCO3(s) ->[\\Delta] CaO(s)")))
    assert "f" in speech(r"x \xrightarrow{f} y")


# --------------------------------------------------------------- the product's own speech


def test_the_speech_of_the_old_shape_is_unchanged() -> None:
    old = (
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><mrow><msub><mtext>H</mtext>'
        "<mn>2</mn></msub><mtext>O</mtext><mtext>(l)</mtext></mrow></math>"
    )
    assert mathml_to_speech(old) == "H 2 O liquid"


# -------------------------------------------------------------------- the HTML writer and scorers


def test_the_primary_scorer_reads_mmultiscripts_as_the_answer_keys_shape() -> None:
    from readablestem.eval.equations import score_mathml

    key = (
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><msubsup><mrow></mrow><mn>6</mn>'
        "<mn>14</mn></msubsup><mtext>C</mtext></math>"
    )
    assert score_mathml(convert(ce_to_latex("^{14}_{6}C")), key).exact_lenient


@pytest.mark.parametrize(
    ("source", "words"),
    [
        ("Zn^2+(aq, 0.10 M)", "Z n 2 plus aqueous, 0.10 molar"),
        ("Zn(aq, 0.10 M)", "Z n aqueous, 0.10 molar"),
        ("^{60}_{28}Ni^*", "nickel 60, atomic number 28, excited state"),
        (
            "CaCO3(s) -> CaO(s) + CO2 ^",
            "C a C O 3 solid, reacts to form C a O solid, plus C O 2 gas given off",
        ),
        (
            "Ag+(aq) + Cl-(aq) -> AgCl v",
            "A g plus aqueous, plus C l minus aqueous, reacts to form A g C l precipitate",
        ),
    ],
)
def test_the_speech_rules_for_conditions_marks_and_excited_nuclides_read_the_new_shape(
    source: str, words: str
) -> None:
    assert mathml_to_speech(convert(ce_to_latex(source))) == words

"""`exact_printed`: LaTeX that prints alike scores right, LaTeX that prints differently stays wrong,
and a pair whose gold is another region's is counted apart (F-580)."""

from __future__ import annotations

import pytest

from readablestem.core.types import Element, Kind
from readablestem.eval import pipeline_eval as pe
from readablestem.eval.equations_printed import exact_printed
from test_eval_support import EQ_A, EQ_F, EQ_V, eq_fix, equation

PRINTS_ALIKE = [
    (r"{\rm d}x", r"\mathrm{d}x"),  # a style command
    (r"\dfrac{a}{b}", r"\frac{a}{b}"),
    (r"\begin{pmatrix}a&b\\c&d\end{pmatrix}", r"\left(\begin{array}{cc}a&b\\c&d\end{array}\right)"),
]

PRINTS_DIFFERENTLY = [
    (r"a+b", r"a-b"),  # a sign
    (r"\frac{a}{b}c", r"\frac{a}{bc}"),  # a structure
    (r"\mathbf{x}+y", r"x+y"),  # bold against plain
]


@pytest.mark.parametrize(("pred", "gold"), PRINTS_ALIKE)
def test_latex_that_prints_alike_scores_right(pred, gold):
    assert exact_printed(pred, gold) and exact_printed(gold, pred)


@pytest.mark.parametrize(("pred", "gold"), PRINTS_DIFFERENTLY)
def test_latex_that_prints_differently_scores_wrong(pred, gold):
    assert not exact_printed(pred, gold)


# A name the answer marks is one name however the key sets it (the product's own reading of a
# name: `operator_names.name_of`). The reverse direction is not the same: an unmarked word is two
# things in the answer, so only the answer's marks decide.
MARKED_NAMES = [
    (r"\operatorname{rref}(A)", r"\mathrm{rref}(A)", r"\mathrm{rank}(A)"),
    (r"\operatorname*{arg\,max}_x f", r"\mathrm{argmax}_x f", r"\mathrm{argmin}_x f"),
    (r"\operatorname{SHA-256}(m)", r"\mathrm{SHA-256}(m)", r"\mathrm{SHA-512}(m)"),
    (r"\operatorname{Cov}(X)", r"\text{Cov}(X)", r"\text{Var}(X)"),
]


@pytest.mark.parametrize(("pred", "gold", "other"), MARKED_NAMES)
def test_a_name_the_answer_marks_matches_the_key_however_it_sets_the_word(pred, gold, other):
    assert exact_printed(pred, gold)
    assert not exact_printed(pred, other)  # another word is another name


@pytest.mark.parametrize(
    ("pred", "gold"),
    [
        # the text of the placeholder outside a name the answer marks: nothing raises, and
        # nothing is read as the first name of the answer
        (r"\text{\operatorname{qzxjkvwqzz}} + \operatorname{rank}A", r"\mathrm{rank}A"),
    ],
)
def test_the_placeholder_text_outside_a_marked_name_is_never_rewritten(pred, gold):
    assert not exact_printed(pred, gold)


def test_no_latex_on_either_side_is_wrong():
    assert not exact_printed(None, "x") and not exact_printed("x", None)


def test_a_pairing_miss_is_counted_apart_and_never_as_right():
    """The file says `a = b + d`, the answer reads it so, and the gold matched to it is `a=b+c`."""
    gold = [
        {**equation("p", 0, EQ_V, "block"), "latex": r"v=\frac{d}{t}"},
        {**equation("p", 1, EQ_A, "block"), "latex": "a=b+c"},
        equation("p", 2, EQ_F, "block"),  # MathML only: nothing to print, and no element for it
    ]
    elements = [
        Element(
            id="p1-e0", kind=Kind.EQUATION, page=0, bbox=(0, 0, 1, 1), order=0,
            text="v = d/t", display="block",
        ),
        Element(
            id="p1-e1", kind=Kind.EQUATION, page=0, bbox=(0, 0, 1, 1), order=1,
            text="a = b + d", display="block",
        ),
    ]  # fmt: skip
    fixes = {"p1-e0": eq_fix("p1-e0", r"v=\frac{d}{t}"), "p1-e1": eq_fix("p1-e1", "a=b+d")}
    row = pe.document_page_item("physics/p", gold, elements, fixes, [], [])
    right, miss = row["pairs"]
    assert (right["exact_printed"], right["pairing_miss"]) == (True, False)
    assert (miss["exact_printed"], miss["pairing_miss"]) == (False, True)
    metrics = pe.document_metrics([row])
    assert metrics["pairing_misses"] == 1
    assert metrics["matched_exact_printed"] == 0.5
    assert metrics["matched_exact_printed_without_pairing_misses"] == 1.0
    # End to end is over the gold that has LaTeX (2 of the 3): one of those two is printed right.
    assert metrics["gold_equations_with_latex"] == 2
    assert metrics["end_to_end_exact_printed"] == 0.5

    # With no LaTeX key (the OpenStax sample is MathML only) nothing is printed and compared: no
    # pair is scored wrong or counted as a pairing miss.
    bare = [{k: v for k, v in g.items() if k != "latex"} for g in gold]
    row = pe.document_page_item("physics/p", bare, elements, fixes, [], [])
    assert all("exact_printed" not in p and "pairing_miss" not in p for p in row["pairs"])
    assert "pairing_misses" not in pe.document_metrics([row])

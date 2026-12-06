"""Chemistry in running text (`pipeline.chem` detection): what is a formula, an ion, a state
symbol, an arrow, a reaction, and what is not (units, variables, footnote marks, words).

Words are given as pieces, `(text, kind)` with kind None for text at body size and "sub" or
"sup" for a lowered or raised piece, as `layout._script_glyphs` hands them over."""

from __future__ import annotations

import pytest

from readablestem.pipeline import chem
from readablestem.pipeline.chem import Word

Piece = str | tuple[str, str]


def word(*pieces: Piece, start: int = 0) -> Word:
    text, kinds = "", []
    for piece in pieces:
        body, kind = (piece, None) if isinstance(piece, str) else piece
        text += body
        kinds += [kind] * len(body)
    return Word(start, start + len(text), text, tuple(kinds))


def label(*pieces: Piece) -> str:
    return chem.label_word(word(*pieces)).label


def cut(*pieces: Piece) -> str:
    """The part of the word that is the formula, sentence marks and wrapping cut off."""
    item = chem.label_word(word(*pieces))
    return item.word.text[item.lo : item.hi]


# ------------------------------------------------------------------------- formulas


@pytest.mark.parametrize(
    "pieces",
    [
        ("H", ("2", "sub"), "O"),
        ("Fe", ("3+", "sup")),
        ("CO", ("2", "sub"), "(g)"),
    ],
)
def test_formulas_and_ions_are_formulas(pieces):
    assert label(*pieces) == "formula"


@pytest.mark.parametrize(
    "pieces",
    [
        ("c", "m", ("3", "sup")),  # a unit
        ("NASA", ("1", "sup")),
        ("O", ("+-", "sup")),
    ],
)
def test_units_variables_footnotes_and_words_are_not_formulas(pieces):
    assert label(*pieces) != "formula"


# ------------------------------------------------------------------------- reactions


def row(*words: Word) -> list[chem.Labelled]:
    """Words laid out one after another with a character between them."""
    placed, at = [], 0
    for w in words:
        placed.append(Word(at, at + len(w.text), w.text, w.kinds))
        at += len(w.text) + 1
    return chem.label_words(placed)


AGCL = word("AgCl(s)")
PLUS = word("+")
ARROW = word("−→")


def test_coefficients_and_bare_words_inside_a_reaction_belong_to_it():
    labelled = row(
        word("2"),
        word("H", ("2", "sub")),
        PLUS,
        word("O", ("2", "sub")),
        word("⇌"),
        word("2"),
        word("H", ("2", "sub"), "O"),
    )
    assert chem.reactions(labelled) == [(0, labelled[-1].last)]
    labelled = row(
        word("HCl"), PLUS, word("NaOH"), ARROW, word("NaCl"), PLUS, word("H", ("2", "sub"), "O")
    )
    assert chem.reactions(labelled) == [(0, labelled[-1].last)]


def test_a_reaction_stops_at_the_words_of_the_sentence():
    labelled = row(
        word("When"),
        word("Mg(s)"),
        PLUS,
        word("HCl(aq)"),
        ARROW,
        word("MgCl", ("2", "sub")),
        word("forms."),
    )
    (start, end) = chem.reactions(labelled)[0]
    assert start == labelled[1].first and end == labelled[5].last


@pytest.mark.parametrize(
    "words",
    [
        [word("x"), word("→"), word("0")],  # a limit
        [word("Na", ("+", "sup")), word("and"), word("Cl", ("−", "sup"))],  # no arrow
    ],
)
def test_arrows_without_chemistry_on_both_sides_are_not_reactions(words):
    assert chem.reactions(row(*words)) == []

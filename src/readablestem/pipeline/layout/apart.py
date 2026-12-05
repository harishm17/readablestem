"""The typed characters of a row that are no part of a formula.

A formula drawn as outlines stands among typed characters: the words of the sentence, an item
tag ("(a)", "c)"), a reference number, the "A" that starts the
next sentence. `set_apart` is the one place that says which characters those are. A picture's
stretch of the row (`blocks._with_stretches`) stops at them, and the ink of a line is cut at them
(`formula_lines.lines_of`, through `figures._prose_in`): a span or a box holds the formula's own
characters and nothing else.
"""

from __future__ import annotations

from collections import Counter

from readablestem.pipeline.layout.glyphs import PICTURE_CHAR
from readablestem.pipeline.layout.lists import is_item_tag
from readablestem.pipeline.layout.shared import _CharInfo, _Row

NUMBER_GAP = 0.3  # a typed number this far (x its size) after an operand is a word of its own
MATHS_DASHES = frozenset("\N{EN DASH}\N{MINUS SIGN}-")
# The English words of one letter. Set upright in the text's own face between two words they are
# the sentence's; a variable is italic or a picture.
ONE_LETTER_WORDS = frozenset("aAI")


def prose_letters(row: _Row, info: _CharInfo, start: int, end: int) -> set[int]:
    """The characters of `row[start:end]` that are letters of a word of the page's text: a run
    of two letters or more that is not set in a maths font (all italic) or in a script, and is
    not a function name written as one (lower case, `sin`, `lim`). "Max's weight" is a word:
    the function is `max`."""
    found: set[int] = set()
    i = start
    while i < end:
        if info.classes[i] != "L" or info.script[i]:
            i += 1
            continue
        j = i
        while j < end and info.classes[j] == "L" and not info.script[j]:
            j += 1
        letters = row.chars[i:j]
        word = "".join(c.c for c in letters)
        named = info.maths_words[i] and word == word.lower()
        if len(letters) >= 2 and not all(c.italic for c in letters) and not named:
            found.update(range(i, j))
        i = j
    return found


def row_colour(row: _Row) -> int:
    """The colour most of a row's typed characters are set in: the colour of the page's text
    (black on all but a handful of pages), lowest when two colours tie."""
    counts = Counter(c.colour for c in row.chars if not c.blank and c.font != "image")
    top = max(counts.values(), default=0)
    return min((colour for colour, n in counts.items() if n == top), default=0)


def set_apart(row: _Row, info: _CharInfo, start: int, end: int) -> set[int]:
    """The characters of `row[start:end]` that are no part of a formula in the row's pictures:
    the letters of a word of the page's text (`prose_letters`); a word of one colour that is not
    the colour of the row's text, which is a link or a reference ("151" in blue); a number
    standing a word space after an operand ("a 151": the page's own reference), where a number in
    a formula follows an operator or touches what it multiplies; an item tag (`is_text_tag`);
    and the one-letter word that opens a sentence or goes with the word after it
    (`is_text_article`)."""
    prose = prose_letters(row, info, start, end)
    found = set(prose)
    text = row_colour(row)
    i = start
    while i < end:
        if row.chars[i].blank or row.chars[i].c == PICTURE_CHAR:
            i += 1
            continue
        j = i  # a word: up to a blank or a picture
        while j < end and not row.chars[j].blank and row.chars[j].c != PICTURE_CHAR:
            j += 1
        word = row.chars[i:j]
        if all(c.colour != text for c in word):
            found.update(range(i, j))
        before = next((k for k in range(i - 1, -1, -1) if not row.chars[k].blank), None)
        number = all(info.classes[k] == "D" and not info.script[k] for k in range(i, j))
        if (
            number
            and before is not None
            and (info.classes[before] in "LDM" or row.chars[before].c in ")]}")
            and row.chars[i].x0 - row.chars[before].x1 >= NUMBER_GAP * row.chars[i].size
        ):
            found.update(range(i, j))
        if is_text_tag(row, info, i, j, before) or is_text_article(row, info, i, j, prose, end):
            found.update(range(i, j))
        i = j
    return found


def is_text_tag(row: _Row, info: _CharInfo, i: int, j: int, before: int | None) -> bool:
    """Is `row[i:j]`, a word, an item tag of the page's text ("(a)", "c)", "2.": `is_item_tag`,
    the list code's recogniser) and not an operand of a formula? It is the text's when it opens
    the line or stands a word space after what is not an operator: after a word or a sentence
    mark ("field: (a)", "and (b)"), or after a picture (a formula the sentence ended with).
    After an operator or touching its left neighbour it is an operand ("x = (a)", "f(x)")."""
    if not is_item_tag("".join(c.c for c in row.chars[i:j])):
        return False
    if before is None:
        return True
    prev, first = row.chars[before], row.chars[i]
    word_space = first.x0 - prev.x1 >= NUMBER_GAP * first.size or before < i - 1
    return word_space and info.classes[before] != "O" and prev.c not in MATHS_DASHES


def is_text_article(row: _Row, info: _CharInfo, i: int, j: int, prose: set[int], end: int) -> bool:
    """Is `row[i:j]` a one-letter word of the text ("A calculator", "a point", "I think")? It is
    one letter of `ONE_LETTER_WORDS`, upright, not a script, with a word of the text right after
    it (a blank, then `prose` letters), so that the "A" after "= 1." is the next sentence's. An
    "A" before an operator or a picture is a variable."""
    if j - i != 1 or row.chars[i].c not in ONE_LETTER_WORDS or row.chars[i].italic:
        return False
    if info.script[i] or info.classes[i] != "L":
        return False
    after = j
    while after < end and row.chars[after].blank:
        after += 1
    return after > j and after in prose

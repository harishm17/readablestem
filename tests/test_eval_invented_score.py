"""The invented-content rules, one by one, and on an output with inventions planted in it."""

from __future__ import annotations

from readablestem.eval.invented import read, score
from readablestem.eval.invented import text as T

PAGE_ONE = """2.1 Speed and Velocity
Average speed is the distance traveled divided by the time it takes to travel it.
A car travels 150 km in 3.2 h, so its average speed is about 47 km/h on that trip.
The jogger's displacement was 304 m north in 2 min and 30 s, a drop of -5 degrees.
v = d / t
Newton's second law says that the net force on an object equals its mass times acceleration.
Position vs. Time Graphs and the
Meaning of Slope
A straight line on this graph means the velocity of the object stays constant over time.
"""
PAGE_TWO = """Access for free at openstax.org. Physics (OpenStax), CC BY 4.0. Page 2 of 2
Temperature (K) 273.15 and 373.15 are the freezing and boiling points of water here.
"""

REFERENCE = T.Reference.from_pages([PAGE_ONE, PAGE_TWO])


def html(body: str) -> str:
    return f"<!doctype html><html lang='en'><body>{body}</body></html>"


def scored(body: str, gold: list[str] | None = None) -> score.Score:
    return score.score_output(REFERENCE, read.read_html(html(body)), gold_equations=gold)


def flagged(result: score.Score, kind: str) -> list[str]:
    return [v.text for v in result.verdicts if v.kind == kind and v.unsupported]


FAITHFUL = (
    "<h2>2.1 Speed and Velocity</h2>"
    "<p>Average speed is the distance traveled divided by the time it takes to travel it.</p>"
    "<p>A car travels 150 km in 3.2 h, so its average speed is about 47 km/h on that trip.</p>"
    "<p>The jogger's displacement was 304 m north in 2 min and 30 s, a drop of -5 degrees.</p>"
    "<h3>Position vs. Time Graphs and the Meaning of Slope</h3>"
    "<p>A straight line on this graph means the velocity of the object stays constant over "
    "time.</p>"
    "<p>Access for free at openstax.org. Physics (OpenStax), CC BY 4.0. Page 2 of 2</p>"
)


# ------------------------------------------------------------------ prose


def test_a_faithful_copy_has_nothing_unsupported():
    result = scored(FAITHFUL)
    for kind in ("sentence", "number", "heading"):
        assert result.counts[kind].n > 0
        assert result.counts[kind].unsupported == 0, kind
    # four paragraphs of 7 words or more; the footer's sentences are shorter
    assert result.counts["sentence"].n == 4
    assert result.counts["heading"].n == 2


def test_an_invented_sentence_is_flagged_and_a_short_one_is_not_a_unit():
    result = scored(
        FAITHFUL + "<p>Remember that students often confuse speed with velocity on tests.</p>"
        "<p>Hint: think carefully.</p>"
    )
    assert flagged(result, "sentence") == [
        "Remember that students often confuse speed with velocity on tests."
    ]
    assert result.counts["sentence"].n == 5  # "Hint: think carefully." has 3 words


# ------------------------------------------------------------------ numbers


def test_a_number_the_pdf_does_not_print_is_flagged_with_its_sign():
    result = scored(
        "<p>The car went 151 km, then 3.2 h, then -47 km/h and 304 m, 1,000 m, 0.50 s.</p>"
        "<p>A drop of 5 degrees.</p><h3>Chapter 99</h3>"
    )
    assert flagged(result, "number") == ["151", "-47", "1000", "0.5", "5", "99"]
    assert result.counts["number"].n == 8


# ------------------------------------------------------------------ equations

GOLD_V = "<math><mi>v</mi><mo>=</mo><mfrac><mi>d</mi><mi>t</mi></mfrac></math>"
GOLD_F = "<math><mi>F</mi><mo>=</mo><mi>m</mi><mi>a</mi></math>"


# ------------------------------------------------------------------ a kept equation number


def _gold_with_tag(extra: str) -> score.Score:
    body = "<p><math><mi>F</mi><mo>=</mo><mi>m</mi><mi>a</mi>" + extra + "</math></p>"
    return scored(body, gold=[GOLD_F])

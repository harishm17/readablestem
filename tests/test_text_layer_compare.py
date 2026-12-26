# ruff: noqa: RUF001
"""Numbers as numbers and capitals as capitals against the PDF's text layer (T2-10, T2-9)."""

from __future__ import annotations

import pytest

from readablestem.config import CHEAP_MODEL, MAIN_MODEL
from readablestem.core.types import Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import text_layer_compare as tl
from readablestem.pipeline.equation_step import text_layer_number_case_checks, transcribe
from readablestem.pipeline.validate import safe_latex_to_mathml
from steps_support import equation_element, make_settings

SETTINGS = make_settings()


def ml(latex: str) -> str:
    return safe_latex_to_mathml(latex, "inline")


def differ(text: str, latex: str) -> bool:
    diff = tl.numbers_differ(text, ml(latex))
    return diff is not None and diff.differ


# ---------------------------------------------------------------------- numbers


@pytest.mark.parametrize(
    ("text", "latex"),
    [
        ("v = 36 m/s", r"v = 63\ \text{m/s}"),
        ("g = 9.81 m/s2", r"g = 98.1\ \text{m/s}^2"),
        ("8.5 cm", r"85\ \text{cm}"),
        ("N = 1023", r"N = 10^{32}"),
        ("t = 12 s", r"t = 21\ \text{s}"),
        ("x = 0.25", r"x = 0.52"),
    ],
)
def test_the_same_digits_in_another_order_are_a_different_number(text, latex):
    assert differ(text, latex)


# ------------------------------------------------------------ in the equation step


def out(latex: str, confidence: float = 0.95) -> dict:
    return {"is_equation": True, "latex": latex, "confidence": confidence}


def by_model(**answers) -> FakeVisionClient:
    table = {MAIN_MODEL: answers.get("main"), CHEAP_MODEL: answers.get("cheap")}
    return FakeVisionClient(responders={"equation": lambda req: table[req.model]})


def run(client, element):
    return transcribe(element, b"\x89PNG crop", client=client, settings=SETTINGS)


def test_a_swapped_number_needs_a_decision_and_lowers_confidence():
    fix = run(by_model(main=out(r"v = 63\ \text{m/s}")), equation_element(text="𝑣 = 36 m/s"))
    assert {c.code for c in fix.failed_checks} == {"number_mismatch"}
    assert fix.review == "required" and fix.status == Status.NEEDS_REVIEW
    assert fix.confidence == pytest.approx(0.95 * 0.6)
    check = next(c for c in fix.checks if c.name == "equation.text_layer_numbers")
    assert check.severity == "warning" and not check.passed


def test_matching_numbers_and_case_pass_and_the_answer_is_accepted():
    fix = run(by_model(main=out(r"g = 9.80\ \text{m/s}^2")), equation_element(text="𝑔= 9.80m/s2"))
    assert fix.status == Status.ACCEPTED and fix.review == "none"
    names = {c.name for c in fix.checks if c.passed}
    assert {"equation.text_layer_numbers", "equation.text_layer_case"} <= names


def test_a_reading_with_nothing_in_it_says_nothing_against_a_font():
    assert tl.stored_wrongly([([("F", "5")], " ")] * 3) == frozenset()


def test_the_checks_are_left_out_without_a_text_layer():
    assert text_layer_number_case_checks(None, ml("x = 1")) == []

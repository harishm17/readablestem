"""WF4. A chemistry exam uploaded with the exam box ticked.

The file is the third exam of MIT 5.111 (12 pages): questions with blanks, tables of
constants, structural formulas drawn on the page, and a periodic table. No decision is made
here. Its recorded answers no longer match what the conversion asks (0.5.28), and a file kept
out of the repository is never sent to record them again (harness.OWED): it converts as
when no model answers, each page as its picture with its own text, and this reads what holds then.
"""

from __future__ import annotations

import harness
import lxml.html
import pytest

pytestmark = pytest.mark.workflow


@pytest.fixture(scope="module")
def exam(site: harness.ReplaySite) -> str:
    return site.convert("w_exam_5111", exam=True)


@pytest.fixture(scope="module")
def student(site: harness.ReplaySite, exam: str) -> lxml.html.HtmlElement:
    return site.student_file(exam)


def test_no_chemical_formula_shows_its_markup(student: lxml.html.HtmlElement) -> None:
    assert "\\ce" not in harness.words(student.xpath("//main")[0])

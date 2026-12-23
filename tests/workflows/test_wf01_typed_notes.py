"""WF1. Typed lecture notes, from upload to the file a student opens.

The file is a chapter of MIT's "Mathematics for Computer Science" (14 pages, 65 equations,
two footnotes), uploaded with no box ticked. No decision is made: these tests read what the
instructor and the student get at that point. Its recorded answers no longer match what the
conversion asks (0.5.28), and a file kept out of the repository is never sent to record them
again (harness.OWED): it converts as when no model answers, and these tests read only what
holds then.
"""

from __future__ import annotations

import re

import harness
import lxml.html
import pytest

pytestmark = pytest.mark.workflow


@pytest.fixture(scope="module")
def notes(site: harness.ReplaySite) -> str:
    return site.convert("w_notes_6042_ch2")


@pytest.fixture(scope="module")
def document_page(site: harness.ReplaySite, notes: str) -> lxml.html.HtmlElement:
    return site.page(f"/jobs/{notes}").xpath("//main")[0]


@pytest.fixture(scope="module")
def student(site: harness.ReplaySite, notes: str) -> lxml.html.HtmlElement:
    return site.student_file(notes)


def test_the_record_says_what_the_conversion_cost(site: harness.ReplaySite, notes: str) -> None:
    cost = site.job(notes).cost_usd
    record = site.page(f"/jobs/{notes}/record").xpath("//main")[0]
    assert f"${cost:.2f}" in harness.words(record)


def test_the_student_file_has_one_top_heading(student: lxml.html.HtmlElement) -> None:
    assert len(student.xpath("//h1")) == 1


def test_no_character_is_left_unreadable(student: lxml.html.HtmlElement) -> None:
    text = harness.words(student.xpath("//main")[0])
    lost = re.findall(r"\[unreadable character\]|[\ufffd\ue000-\uf8ff]", text)
    assert lost == []


@harness.finding("F-302")
def test_every_equation_has_words_for_a_screen_reader(student: lxml.html.HtmlElement) -> None:
    equations = student.xpath("//math")
    assert equations
    assert [m.get("id") for m in equations if not (m.get("alttext") or "").strip()] == []


def test_the_student_file_says_it_has_not_been_checked(student: lxml.html.HtmlElement) -> None:
    # No decision has been made, so the file may not tell a student that anyone checked it.
    (about,) = student.xpath('//main//section[@id="about-conversion"]')
    assert "has not been reviewed by a person" in harness.words(about)

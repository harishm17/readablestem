"""What a conversion knows of a file before its pages are read (`pdf_pages.page_facts`), on PDFs
built here: which pages are read and which way up, the file's title and language, what it refuses,
and what it says of text the page does not show."""

from __future__ import annotations

import logging
from pathlib import Path

import pymupdf
import pytest

from readablestem.core import images
from readablestem.pipeline.pdf_pages import PdfRefused, page_facts
from steps_support import converted

LECTURE = Path(__file__).parent / "fixtures" / "layout" / "lecture_notes.pdf"
SLIDE = (720.0, 540.0)
WIDE = (720.0, 405.0)  # 16:9
LETTER = (792.0, 612.0)  # a letter sheet on its side


def one_page(text: str, **save) -> bytes:
    doc = pymupdf.open()
    doc.new_page(width=612, height=792).insert_text((72, 100), text, fontsize=11)
    return doc.tobytes(**save)


@pytest.mark.parametrize("turn", [90, 270])
def test_a_page_saved_sideways_with_no_rotate_is_read_as_the_page_it_shows(turn):
    # A landscape page printed to PDF: every line runs up (or down) the page and /Rotate is 0.
    # It is turned before it is read, so its lines are read from the top; a short label
    # set sideways on an upright page turns nothing.
    lines = [
        "Results of the second experiment",
        "The measured values agree with the model within the error of the instrument.",
        "Each run was repeated three times and the mean of the three is reported.",
    ]
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, line in enumerate(lines):
        at = (90 + 26 * i, 760) if turn == 90 else (500 - 26 * i, 80)
        page.insert_text(at, line, fontsize=12, rotate=turn)
    pdf = doc.tobytes()

    result = converted(pdf)
    assert [e.text for e in result.elements] == lines
    assert result.page_sizes == {0: (842.0, 595.0)}

    upright = pymupdf.open()
    plain = upright.new_page(width=595, height=842)
    for i in range(3):
        text = "An upright page whose body text runs along its lines, as usual."
        plain.insert_text((72, 100 + 15 * i), text, fontsize=11)
    plain.insert_text((30, 600), "Axis label", fontsize=9, rotate=90)
    assert page_facts.read(upright.tobytes()).page_sizes == [(595.0, 842.0)]


def test_the_pages_asked_for_are_read_once_each_in_the_files_order():
    doc = pymupdf.open()
    for number in range(3):
        page = doc.new_page(width=500 + number, height=700)
        page.insert_text((72, 100), f"Text on page {number + 1}.", fontsize=11)
    facts = page_facts.read(doc.tobytes(), pages=[2, 0, 2], max_pages=2)
    assert facts.pages == [0, 2] and facts.page_count == 3
    assert facts.page_sizes == [(500.0, 700.0), (502.0, 700.0)]
    assert [route.page for route in facts.routes] == [0, 2]


def test_a_page_with_words_only_in_its_margin_is_read_and_one_with_only_its_number_is_not():
    doc = pymupdf.open()
    for number in range(4):
        page = doc.new_page(width=612, height=792)
        page.insert_text((300, 770), str(number + 1), fontsize=11)
        if number:
            page.insert_text((72, 40), f"Question {number}. State the law it obeys.", fontsize=11)
    assert [route.page for route in page_facts.read(doc.tobytes()).routes] == [1, 2, 3]


def test_photographs_of_one_size_are_not_decoded_to_tell_them_apart(monkeypatch):
    """A file of many photographs was refused for the time that took."""
    monkeypatch.setattr(images, "DECODE_BUDGET_S", 0.0)
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 60), "The bench before and after.", fontsize=11)
    for k, shade in enumerate((60, 180)):
        photo = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 40, 30), False)
        photo.clear_with(shade)
        page.insert_image((72, 100 + 300 * k, 472, 390 + 300 * k), pixmap=photo)
    assert [route.page for route in page_facts.read(doc.tobytes()).routes] == [0]


def test_the_title_and_the_language_are_the_files_own():
    facts = page_facts.read(LECTURE.read_bytes())
    assert (facts.title, facts.lang) == ("Motion in One Dimension: Lecture Notes", "en")


def test_password_protected_pdf_is_refused_but_owner_only_protection_is_fine():
    secret = one_page(
        "Private lecture text.",
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="user",
        owner_pw="owner",
    )
    with pytest.raises(PdfRefused) as exc:
        page_facts.read(secret)
    assert exc.value.code == "encrypted"
    assert "Private" not in str(exc.value)

    restricted = one_page(
        "Readable lecture text.",
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner",
        permissions=0,
    )
    assert [e.text for e in converted(restricted).elements] == ["Readable lecture text."]


def test_a_conversion_logs_no_words_of_the_document(caplog):
    caplog.set_level(logging.DEBUG)
    assert converted(one_page("Confidential student feedback here.")).elements
    assert "Confidential" not in caplog.text


def test_a_page_whose_file_says_other_words_than_it_prints_has_a_notice():
    """A tagged PDF can give a figure's labels an ActualText of the whole figure's alt text."""
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(("Income per person has grown at different rates since 1870.",) * 3):
        page.insert_text((72, 100 + 16 * i), line, fontname="helv", fontsize=11)
    marked = (
        b"/Span <</ActualText (Figure 1)>> BDC BT /helv 9 Tf 1 0 0 1 120 %d Tm (%s) Tj ET EMC\n"
    )
    stream = b"".join(marked % (y, word) for y, word in ((300, b"Switzerland"), (330, b"Nigeria")))
    xref = page.get_contents()[-1]
    doc.update_stream(xref, doc.xref_stream(xref) + stream)
    # ...while on a page where ActualText only says that a hyphen at a line end is a soft one, the
    # two readings say the same words.
    page = doc.new_page()
    page.insert_text((72, 80), "Growth.", fontname="helv", fontsize=11)
    xref = page.get_contents()[-1]
    soft = (
        b"BT /helv 11 Tf 1 0 0 1 72 692 Tm (The larger model shows clear signs of over) Tj "
        b"/Span <</ActualText <FEFF00AD>>> BDC (-) Tj EMC "
        b"1 0 0 1 72 676 Tm (fitting on the smaller of the two sets.) Tj ET\n"
    )
    doc.update_stream(xref, doc.xref_stream(xref) + soft)
    notices = page_facts.read(doc.tobytes()).notices
    assert [n.page for n in notices if n.code == "actualtext_ignored"] == [0]


# --------------------------------------------------------------------------- slide decks


def title_slide(text: str, size: float = 66.0, size_of_page=SLIDE) -> tuple:
    return size_of_page, [(text, 240, size), ("A short subtitle for this talk", 330, 24)]


def slide(title: str, *lines: str, size_of_page=SLIDE, ordinary: float = 36.0) -> tuple:
    body = [(line, 150 + 50 * i, 20) for i, line in enumerate(lines)]
    return size_of_page, [(title, 80, ordinary), *body]


def deck_pdf(pages: list[tuple]) -> bytes:
    """A PDF with no creator, no labels and no theme: a page is (size, [(text, y, font size)])."""
    doc = pymupdf.open()
    for (width, height), lines in pages:
        page = doc.new_page(width=width, height=height)
        for text, y, size in lines:
            page.insert_text((60, y), text, fontsize=size)
    data = doc.tobytes()
    doc.close()
    return data


def test_a_selection_of_pages_is_read_as_a_deck_of_those_pages():
    pdf = (LECTURE.parent / "latex" / "slides_steps.pdf").read_bytes()
    assert page_facts.read(pdf, pages=[0, 1, 2]).pages == [2]  # three steps of one slide


def test_a_powerpoint_style_deck_loses_its_earlier_steps_and_only_when_it_has_titles():
    one = ["Wave one rises"]
    two = [*one, "Wave two follows"]
    three = [*two, "Wave three ends"]
    # A deck printed to PDF is on a letter sheet turned on its side: its titles make it a deck.
    for sheet in (SLIDE, LETTER):
        pages = [
            slide("Waves", *one, size_of_page=sheet),
            slide("Waves", *two, size_of_page=sheet),
            slide("Waves", *three, size_of_page=sheet),
            slide("Energy", "Energy is conserved", size_of_page=sheet),
        ]
        # the first two pages are steps of the third
        assert page_facts.read(deck_pdf(pages)).pages == [2, 3]
        # the same pages with no title on any of them are not slides: nothing is dropped
        plain = [(size, [(t, y, 20) for t, y, _ in lines[1:]]) for size, lines in pages]
        assert page_facts.read(deck_pdf(plain)).pages == [0, 1, 2, 3]


def test_a_second_title_slide_or_a_new_page_size_starts_a_second_deck():
    for second in (SLIDE, WIDE):
        pages = [
            title_slide("First Lecture"),
            slide("Alpha", "First point"),
            slide("Beta", "Second point"),
            # a slide may set its title in 80 points: it is a slide title like the others
            slide("Loud", *(f"Point {n} of the loud slide" for n in range(5)), ordinary=80.0),
            title_slide("Second Lecture", 50.0, second),
            slide("Gamma", "Third point", size_of_page=second),
            slide("Delta", "Fourth point", size_of_page=second),
        ]
        if second == WIDE:  # a new size alone is enough: its first page need not be a title slide
            pages[4] = slide("Second Lecture", "A line", size_of_page=second, ordinary=50.0)
        decks = page_facts.read(deck_pdf(pages)).deck_pages
        first, other = decks[0], decks[4]
        assert first != other
        assert [decks[n] for n in range(7)] == [first] * 4 + [other] * 3

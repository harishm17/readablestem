"""The page labels of the output's page markers (pipeline/page_labels.py): the PDF's own
page label, else the number printed in the margin when pages agree, else none; and a part
cut out of a larger file keeps its pages' labels (web/pdf_probe.py)."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from readablestem.pipeline.page_labels import read
from readablestem.web import pdf_probe

LATEX = Path(__file__).parent / "fixtures" / "layout" / "latex"


def make_pdf(footers: list[str | None], *, labels: list[dict] | None = None) -> bytes:
    """A PDF with one body line per page and, when given, text in the bottom margin."""
    doc = pymupdf.open()
    for number, footer in enumerate(footers):
        page = doc.new_page()
        page.insert_text((72, 100), f"Body text of page {number}.")
        if footer is not None:
            page.insert_text((290, page.rect.height - 30), footer)
    if labels:
        doc.set_page_labels(labels)
    return doc.tobytes()


def test_the_pdfs_own_labels_come_first():
    pdf = make_pdf(
        ["9", "9", "9", "9"],  # printed numbers that disagree with the labels
        labels=[
            {"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
            {"startpage": 2, "prefix": "", "style": "D", "firstpagenum": 1},
        ],
    )
    assert read(pdf, range(4)) == {0: "i", 1: "ii", 2: "1", 3: "2"}


def test_printed_numbers_that_agree_on_an_offset_are_the_labels():
    # a cover and a contents page, then pages printed 1, 2, 3
    pdf = make_pdf([None, None, "1", "2", "3"])
    assert read(pdf, range(5)) == {2: "1", 3: "2", 4: "3"}


def test_roman_numbers_are_read_apart_from_arabic_ones():
    pdf = make_pdf(["i", "ii", "iii", "1", "2"])
    assert read(pdf, range(5)) == {0: "i", 1: "ii", 2: "iii", 3: "1", 4: "2"}


def test_the_number_the_page_reader_saw_labels_a_page_with_no_text_layer():
    scan = make_pdf([None] * 6)  # pages with no printed number to read
    # the reader's numbers agree on one offset; "9" is a figure number, "p4" is page 4
    heard = {1: "2", 2: "3", 3: "p4", 4: "9"}
    assert read(scan, range(6), reader=heard) == {1: "2", 2: "3", 3: "4"}
    # a number alone in the document is taken; a two-up page shows both of its numbers
    assert read(scan, range(6), reader={2: "Page 7"}) == {2: "7"}
    assert read(scan, range(6), reader={2: "7-8"}) == {2: "7-8"}
    # a page whose margin number and reader's number disagree has neither (page 5: "8" against
    # "6"); one that agrees (page 4) counts once
    printed = make_pdf([None, None, None, None, "5", "8"])
    assert read(printed, range(6), reader={1: "2", 2: "3", 3: "4", 5: "6"}) == {
        1: "2",
        2: "3",
        3: "4",
        4: "5",
    }
    # a two-up page is labelled only when its first number agrees with the others' offset
    assert read(scan, range(6), reader={1: "2", 2: "3", 3: "4", 4: "5-6"})[4] == "5-6"
    assert 4 not in read(scan, range(6), reader={1: "2", 2: "3", 3: "4", 4: "9-10"})


def test_the_page_numbers_of_latex_documents_are_found_and_slides_have_their_frame_numbers():
    def found(name: str, pages: int) -> dict[int, str]:
        return read((LATEX / name).read_bytes(), range(pages))

    assert found("tables.pdf", 4) == {0: "1", 1: "2", 2: "3", 3: "4"}
    assert found("calculus_notes.pdf", 2) == {0: "1", 1: "2"}
    # a Beamer deck's own labels (hyperref: one per frame, written as UTF-16) are its slide numbers
    assert found("kinematics_slides.pdf", 3) == {0: "1", 1: "2", 2: "3"}


def test_a_part_cut_from_a_file_keeps_its_pages_labels():
    source = make_pdf(
        ["a", "b", "c", "d", "e"],
        labels=[
            {"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
            {"startpage": 2, "prefix": "", "style": "D", "firstpagenum": 1},
        ],
    )
    part = pdf_probe.extract(source, [1, 3, 4])
    assert read(part, range(3)) == {0: "ii", 1: "2", 2: "3"}

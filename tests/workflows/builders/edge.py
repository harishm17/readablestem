"""Edge cases of the upload: files that are not what their name says, locked files, long
files, and pages that are only pictures. First made in the
audit of November 9, 2026, where the long and picture-only files were cut from public slides;
here they are made from text written for the test, so nothing has to be fetched."""

from __future__ import annotations

import pymupdf

from . import fixture

ORIGIN = "audit lane B edge files, 2026-11-09"

TOPICS = (
    "variables and types",
    "branching",
    "loops",
    "functions",
    "tuples and lists",
    "dictionaries",
    "recursion",
    "testing and debugging",
    "program efficiency",
    "searching and sorting",
)


def lecture(pages: int) -> pymupdf.Document:
    """A typed lecture handout: each page has a heading, a paragraph and three points."""
    doc = pymupdf.open()
    for number in range(pages):
        topic = TOPICS[number % len(TOPICS)]
        page = doc.new_page()
        page.insert_text((72, 80), f"Lecture {number + 1}: {topic}", fontsize=20)
        page.insert_textbox(
            pymupdf.Rect(72, 110, 540, 220),
            f"Today's lecture is about {topic}. We start from an example, name each part of it, and "
            f"then write a short program that uses it. Page {number + 1} ends with three points to "
            "remember before the next class.",
            fontsize=12,
        )
        for point in range(3):
            page.insert_text(
                (90, 250 + 24 * point),
                f"{point + 1}. Point {point + 1} about {topic}.",
                fontsize=12,
            )
        page.insert_text((300, 760), str(number + 1), fontsize=9)
    return doc


def _needs_password(data: bytes) -> None:
    if not pymupdf.open(stream=data, filetype="pdf").needs_pass:
        raise AssertionError("the file opens without a password")


@fixture("not-a-pdf.pdf", origin=ORIGIN, shows="plain text in a file named .pdf")
def text_named_pdf() -> bytes:
    return b"Hello, this is plain text pretending to be a PDF. Lecture 3 notes.\n"


@fixture("empty.pdf", origin=ORIGIN, shows="a file of zero bytes")
def empty_file() -> bytes:
    return b""

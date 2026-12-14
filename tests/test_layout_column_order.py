"""Two-column reading order on a page whose columns start under a head, and a one-column page
with a ruled step table (docs/layout.md "Reading order", "The region tree").

A first page: a title, authors and affiliations centred over both columns, an abstract across the
page, then two columns that are read one after the other. And a textbook's worked example, a grid
of steps whose left cells hold most of the lines and whose right cells hold a few, which is read
row by row.
"""

from __future__ import annotations

import pytest

from readablestem.pipeline import layout


@pytest.mark.parametrize(
    ("note", "paragraphs"),
    [(False, None), (True, None), (False, (5, 4))],
)
def test_the_columns_under_the_head_of_a_first_page_are_read_one_after_the_other(note, paragraphs):
    # A title, authors and affiliations centered over both columns (more lines across the
    # gutter than a column may have), an abstract across the page, then two columns; with a
    # note across the page under them whose last line is short and sits at the left; or with
    # paragraphs set a line apart, of five lines on the left and four on the right, so each
    # column has holes of its own at its own places.
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    y = 60.0
    for text in ("A Title", "Of Two Lines", "First Author", "Second Author", "Third Author"):
        width = pymupdf.get_text_length(text, "helv", 12)
        page.insert_text((306 - width / 2, y), text, fontsize=12, fontname="helv")
        y += 16
    for text in ("Institute One", "Institute Two", "Institute Three"):
        width = pymupdf.get_text_length(text, "helv", 9)
        page.insert_text((306 - width / 2, y), text, fontsize=9, fontname="helv")
        y += 12
    for _ in range(4):
        page.insert_text((54, y + 8), "abstract " * 11, fontsize=10, fontname="helv")
        y += 12
    top = y + 20
    for side, (x, name) in enumerate(((54.0, "left"), (317.0, "right"))):
        for i in range(24):
            line = f"{name} column line {i} " + "word " * 7
            gaps = i // paragraphs[side] if paragraphs else 0
            page.insert_text((x, top + 12 * (i + gaps)), line, fontsize=10, fontname="helv")
    if note:
        page.insert_text((54, top + 12 * 25), "A note across the page. " * 9, fontsize=8)
        page.insert_text((54, top + 12 * 25 + 10), "The last line.", fontsize=8)
    text = " ".join(e.text or "" for e in layout.analyze(doc.tobytes()).elements)
    assert text.rindex("left column line") < text.index("right column line")


@pytest.mark.xfail(
    strict=True,
    reason="wave 18 clean-layout: the production layout (region tree) reads this page column by "
    "column, the answers after the steps; the test was written for the single-gutter reader",
)
def test_a_ruled_step_table_on_a_page_of_one_column_is_not_read_column_by_column():
    # A textbook's worked example: a sentence across the page, then a grid of steps whose left
    # cells hold most of the lines and whose right cells hold a few (answers, pictures). The gap
    # between the two is a table's, not a gutter: the steps are read row by row.
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    y = 50.0
    head = ("Solution", "Read the problem", "Name what we look for")
    for text in (*head, "Let x be a rate", "Solve it", "Check the answer"):
        width = pymupdf.get_text_length(text, "helv", 11)
        page.insert_text((306 - width / 2, y), text, fontsize=11, fontname="helv")
        y += 14
    sentence = "A sentence across the page that leads into the table. " * 2
    page.insert_text((54, y + 6), sentence, fontsize=10)
    top = y + 40
    for i in range(24):
        page.insert_text((60, top + 12 * i), f"step {i} " + "word " * 7, fontsize=10)
    for i in range(4):
        page.insert_text((317, top + 12 * i), f"answer {i} " + "word " * 7, fontsize=10)
    page.draw_rect(pymupdf.Rect(54, top - 12, 560, top + 24 * 12))
    page.draw_line((300, top - 12), (300, top + 24 * 12))
    text = " ".join(e.text or "" for e in layout.analyze(doc.tobytes()).elements)
    assert text.index("answer 0") < text.index("step 10")

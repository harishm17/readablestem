"""Two-column reading order on a page whose columns start under a head (docs/layout.md
"Reading order", "The region tree").

A first page: a title, authors and affiliations centred over both columns, an abstract across the
page, then two columns that are read one after the other.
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


@pytest.mark.parametrize(
    ("words", "columns"),
    [
        ("η ενέργεια ενός κλειστού συστήματος μένει ίδια όταν τίποτα δεν περνά", 2),
        ("энергия замкнутой системы остается прежней если ничто не проходит", 2),
        ("האנרגיה של מערכת סגורה נשארת קבועה כאשר דבר אינו חוצה את הגבול", 2),
        ("the energy of a closed system stays the same when nothing crosses it", 4),
        ("the energy of a closed system stays the same when nothing crosses it", 5),
    ],
    ids=["greek", "cyrillic", "hebrew", "four columns", "five columns"],
)
def test_each_column_is_read_whole_in_any_script_and_at_any_count(words, columns):
    # Four paragraphs a column, each column a little lower than the one before. A page in letters
    # other than Latin had no columns, nor had one of more than three: it was read line by line
    # across the gutters.
    import itertools

    import pymupdf

    hebrew = "\u05d0" <= words[0] <= "\u05ea"
    font = pymupdf.Font(fontfile="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    writer = pymupdf.TextWriter(page.rect)
    step = 520 / columns
    supply = itertools.cycle(words.split())
    for column in range(columns):
        y = 90.0
        for _ in range(4):
            y += 4 + 1.1 * column
            for row in range(9):
                room = (step - 16) * (0.5 if row == 8 else 1)
                line = next(supply)
                while font.text_length(longer := f"{line} {next(supply)}", 9) <= room:
                    line = longer
                line += "." if row == 8 else ""  # (or the next column goes on with it)
                x = 46 + step * column
                if hebrew:
                    x += step - 16 - font.text_length(line, 9)
                writer.append((x, y), line, font=font, fontsize=9, right_to_left=hebrew)
                y += 11.5
    writer.write_text(page)
    elements = layout.analyze(doc.tobytes()).elements
    assert all(e.bbox[2] - e.bbox[0] < step for e in elements)  # nothing runs over a gutter
    read = [k for k, _ in itertools.groupby(int((e.bbox[0] - 40) // step) for e in elements)]
    if hebrew:  # (the columns themselves are still taken from the left: docs/layout.md)
        read.sort()
    assert read == list(range(columns))

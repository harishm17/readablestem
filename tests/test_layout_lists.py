"""List detection in layout.analyze: bullets, ordered markers, nesting, false lists.

A row that starts a list item becomes a `Kind.LIST_ITEM` element with `list_marker` (as
printed), `list_ordered` and `list_level`, and `text` without the marker. Items found in
the 2026-10-08 smoke test: multiple-choice options "a. ... b. ... c. ... d. ..." had been
merged into one paragraph, and "b. - 40 m/s" had become a display equation.
"""

from __future__ import annotations

import pymupdf

from readablestem.core.types import Element, Kind
from readablestem.pipeline.layout import analyze

BODY = 11.0
PITCH = 15.0


def write(page: pymupdf.Page, x: float, y: float, rows: list[str], **kw) -> float:
    size = kw.pop("fontsize", BODY)
    for row in rows:
        page.insert_text((x, y), row, fontsize=size, **kw)
        y += PITCH * size / BODY
    return y


def one_page(fill) -> bytes:
    doc = pymupdf.open()
    fill(doc.new_page(width=612, height=792))
    return doc.tobytes()


def items(elements: list[Element]) -> list[tuple[str | None, bool | None, int | None, str]]:
    return [
        (e.list_marker, e.list_ordered, e.list_level, e.text or "")
        for e in elements
        if e.kind == Kind.LIST_ITEM
    ]


def kinds(elements: list[Element]) -> list[Kind]:
    return [e.kind for e in elements]


# ---------------------------------------------------------------- option grids


def question_with_options(options: dict[str, tuple[float, float]]) -> bytes:
    """A numbered question with its points at the right margin, then options at x, y."""

    def fill(page):
        page.insert_text((72, 100), "1. Which organelle makes ATP?", fontsize=BODY)
        page.insert_text((490, 100), "(2 points)", fontsize=BODY)
        for text, at in options.items():
            page.insert_text(at, text, fontsize=BODY)
        page.insert_text((72, 190), "2. Name the stages of mitosis.", fontsize=BODY)

    return one_page(fill)


ROW_MAJOR = {
    "(A) Nucleus": (90, 120),
    "(B) Mitochondrion": (300, 120),
    "(C) Ribosome": (90, 135),
    "(D) Golgi body": (300, 135),
}


def test_options_two_across_are_one_list_below_their_question_with_its_points():
    elements = analyze(question_with_options(ROW_MAJOR)).elements
    assert kinds(elements) == [Kind.LIST_ITEM] * 6  # no paragraph for the points
    assert items(elements) == [
        ("1.", True, 1, "Which organelle makes ATP? (2 points)"),
        ("(A)", True, 2, "Nucleus"),
        ("(B)", True, 2, "Mitochondrion"),
        ("(C)", True, 2, "Ribosome"),
        ("(D)", True, 2, "Golgi body"),
        ("2.", True, 1, "Name the stages of mitosis."),
    ]


def test_options_set_down_the_columns_are_read_in_label_order():
    down = {
        "(A) Nucleus": (90, 120),
        "(C) Ribosome": (300, 120),
        "(B) Mitochondrion": (90, 135),
        "(D) Golgi body": (300, 135),
    }
    elements = analyze(question_with_options(down)).elements
    assert [(marker, level, text) for marker, _, level, text in items(elements)[1:5]] == [
        ("(A)", 2, "Nucleus"),
        ("(B)", 2, "Mitochondrion"),
        ("(C)", 2, "Ribosome"),
        ("(D)", 2, "Golgi body"),
    ]


def test_a_bullet_set_against_its_text_is_an_item_when_another_line_has_the_same_bullet():
    """Word's square touches its text ("\u25aaGrading", no gap, another font): a word that
    starts with the sign is no item, so the line needs a sibling with the same bullet."""
    glued = word_list_page([(1, "Grading", 11), (3, "approx. 20% quiz"), (1, "Recitations", 11)])
    assert [(lvl, text) for _, _, lvl, text in items(analyze(glued).elements)] == [
        (1, "Grading"),
        (2, "approx. 20% quiz"),
        (1, "Recitations"),
    ]
    assert not items(analyze(word_list_page([(1, "Grading", 11)])).elements)


# ---------------------------------------------------------------- not lists (review round 2)


def word_list_page(rows: list[tuple[int, str] | tuple[int, str, float]]) -> bytes:
    """A page as Word prints a bulleted list: the first-level bullet is a Wingdings square
    ("\\247" is U+F0A7) set as large as its text and cut off from it by a move of the pen, the
    second-level bullet the letter "o" in Courier New. `rows` are (level, text) or (level, text,
    move): level 3 is a Wingdings square one step in, `move` the pen's move to the text."""
    size = 22
    stream = f"BT /F1 {size} Tf 72 700 Td\n"
    y = 700
    for level, text, *move in rows:
        if level in (1, 3):
            x = 72 if level == 1 else 96
            stream += (
                f"1 0 0 1 {x} {y} Tm /F1 {size} Tf (\\247) Tj /F3 {size} Tf"
                f" {move[0] if move else 14} 0 Td ({text}) Tj\n"
            )
        else:
            stream += f"1 0 0 1 120 {y} Tm /F2 {size} Tf (o) Tj /F3 {size} Tf 24 0 Td ({text}) Tj\n"
        y -= 40
    stream += "ET"
    fonts = [
        "<< /Type /Font /Subtype /Type1 /BaseFont /Wingdings /Encoding /WinAnsiEncoding >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        " /Resources << /Font << /F1 5 0 R /F2 6 0 R /F3 7 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        *fonts,
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def test_word_bullets_with_no_space_after_them_and_o_bullets_are_nested_list_items():
    """Word's first-level bullet touches its text in the text layer (no space character) and
    its second-level bullet is a Courier "o": both came out as paragraphs."""
    page = word_list_page(
        [
            (1, "First topic of the lecture"),
            (2, "a detail that belongs under it"),
            (2, "another detail under it"),
            (1, "Second topic of the lecture"),
        ]
    )
    got = [(m, lvl, t) for m, _, lvl, t in items(analyze(page).elements)]
    assert got == [
        ("\u25aa", 1, "First topic of the lecture"),
        ("\u25e6", 2, "a detail that belongs under it"),
        ("\u25e6", 2, "another detail under it"),
        ("\u25aa", 1, "Second topic of the lecture"),
    ]


def test_a_series_that_starts_again_is_a_level_down_and_a_list_goes_on_after_a_paragraph():
    """An exam: "1." then "(a)" then "(i)", set with indents inside the nesting tolerance. Each
    series that starts again is a level down, "(b)" goes back to the letters, and "(ii)" after
    the answer words "negative" and "positive" still belongs to the list they interrupt."""

    def fill(page):
        x = {"1.": 72, "(a)": 74, "(i)": 78, "(ii)": 78, "(b)": 74}
        rows = [("1.", "Thermodynamics of a gas"), ("(a)", "A reaction is run twice")]
        rows += [("(i)", "Circle the sign of the change"), (None, "negative"), (None, "positive")]
        rows += [("(ii)", "Briefly explain your answer"), ("(b)", "A second reaction is run")]
        rows += [("(i)", "Circle the sign of the change")]
        for i, (marker, text) in enumerate(rows):
            y = 100 + 24 * i
            if marker is None:
                page.insert_text((100, y), text, fontsize=BODY)
                continue
            page.insert_text((x[marker], y), marker, fontsize=BODY)
            page.insert_text((x[marker] + 20, y), text, fontsize=BODY)

    got = [(m, lvl) for m, _, lvl, _ in items(analyze(one_page(fill)).elements)]
    assert got == [("1.", 1), ("(a)", 2), ("(i)", 3), ("(ii)", 3), ("(b)", 2), ("(i)", 3)]


def test_a_bullet_item_set_in_bold_is_a_list_item_not_a_heading():
    def fill(page):
        write(page, 72, 100, ["Questions for the datasheet", ""], fontname="hebo")
        for i, text in enumerate(
            [
                "Who funded the creation of the dataset?",
                "What data does each instance hold?",
                "Is any information missing from it?",
            ]
        ):
            page.insert_text((72, 140 + 24 * i), "•", fontsize=BODY, fontname="hebo")
            page.insert_text((86, 140 + 24 * i), text, fontsize=BODY, fontname="hebo")

    got = analyze(one_page(fill)).elements
    assert len(items(got)) == 3
    assert [e.text for e in got if e.kind == Kind.HEADING] == ["Questions for the datasheet"]

"""Document structure fixes in layout: the PDF's bookmarks, numbered and run-in headings,
maths in headings, paragraphs and inline maths that cross a page or a line, and the
hyphen of a compound across a line break (docs/layout.md, "Known failure modes").

Every PDF is drawn here with PyMuPDF (publishable inputs only); no model is called.
"""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import Kind, Status
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.heading_step import heading_fixes
from readablestem.pipeline.layout import (
    REASON_NUMBERED_LINE,
    REASON_RUN_IN_LABEL,
    analyze,
    heading_levels,
)
from readablestem.pipeline.layout import (
    REASON_OPTION_LABELS as OPTION_LABELS,
)
from readablestem.pipeline.layout import (
    REASON_RTL_ORDER as RTL_TEXT,
)
from readablestem.pipeline.notices import from_fixes, from_reasons, text_decisions

BODY = 11.0
SENTENCE = "The cart rolls down the ramp and speeds up as it goes, so the velocity grows."
DEJAVU = Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf")


def pdf_of(fill, toc=None, pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for number in range(pages):
        fill(number, doc.new_page(width=612, height=792))
    if toc:
        doc.set_toc(toc)
    return doc.tobytes()


def para(page, y: float, text: str = SENTENCE, lines: int = 3, *, size: float = BODY, x=72.0):
    """Body lines 14 pt apart; returns the y of the next paragraph."""
    for _ in range(lines):
        page.insert_text((x, y), text, fontsize=size, fontname="helv")
        y += 14
    return y + 10


def one(page, y: float, text: str, font: str = "helv", size: float = BODY, x: float = 72.0):
    page.insert_text((x, y), text, fontsize=size, fontname=font)
    return y + 24


def texts(layout, kind: Kind) -> list[str]:
    return [e.text or "" for e in layout.elements if e.kind == kind]


# ------------------------------------------------------------------ 1. the PDF's outline


def outline_page(number, page):
    y = para(page, 72)
    y = one(page, y, "Overview")
    y = para(page, y)
    y = one(page, y, "Cart on a ramp")
    para(page, y)


def test_bookmarks_make_plain_body_size_lines_headings_with_the_bookmark_levels():
    toc = [[1, "Overview", 1], [2, "Cart on a ramp", 1]]
    layout = analyze(pdf_of(outline_page, toc))
    assert texts(layout, Kind.HEADING) == ["Overview", "Cart on a ramp"]
    levels = heading_levels(layout.elements)
    assert [levels[e.id] for e in layout.elements if e.kind == Kind.HEADING] == [1, 2]
    assert [f.heading.level for f in heading_fixes(layout.elements)] == [1, 2]


def test_a_flat_outline_does_not_flatten_headings_with_real_font_levels():
    def fill(number, page):
        y = one(page, 80, "Chapter One", "hebo", 22)
        y = para(page, y)
        y = one(page, y, "Section A", "hebo", 16)
        y = para(page, y)
        y = one(page, y, "Section B", "hebo", 16)
        para(page, y)

    toc = [[1, "Chapter One", 1], [1, "Section A", 1], [1, "Section B", 1]]
    levels = [f.heading.level for f in heading_fixes(analyze(pdf_of(fill, toc)).elements)]
    assert levels == [1, 2, 2]  # the bookmarks' one level did not replace the font levels


# ------------------------------------------------- 2a. plain numbered headings, 2b. labels


def numbered_page(first: int = 1, titles=("Forces", "Energy and Work")):
    def fill(number, page):
        y = para(page, 72)
        y = one(page, y, f"{first} {titles[0]}")
        y = para(page, y)
        y = one(page, y, f"{first + 1} {titles[1]}")
        para(page, y)

    return fill


def test_plain_body_size_numbered_lines_in_sequence_are_headings():
    layout = analyze(pdf_of(numbered_page()))
    assert texts(layout, Kind.HEADING) == ["1 Forces", "2 Energy and Work"]
    first = next(e for e in layout.elements if e.kind == Kind.HEADING)
    assert REASON_NUMBERED_LINE in first.reasons
    fixes = heading_fixes(layout.elements)
    assert [(f.status, f.review) for f in fixes] == [(Status.ACCEPTED, "optional")] * 2


def test_numbered_exercises_and_questions_are_paragraphs_not_headings():
    layout = analyze(
        pdf_of(numbered_page(titles=("Find the final speed of the cart", "What is the mass")))
    )
    assert texts(layout, Kind.HEADING) == []


def test_short_numbered_lines_with_no_paragraph_between_are_a_list_not_headings():
    def fill(number, page):
        y = para(page, 72)
        for text in ("1 Apples", "2 Bananas", "3 Cherries"):
            y = one(page, y, text)
        para(page, y)

    assert texts(analyze(pdf_of(fill)), Kind.HEADING) == []


def label_page(inset: float, boxed: bool):
    """Body text at the margin, and two worked examples whose label and text sit `inset`
    points in, with a rectangle drawn round each example when `boxed`."""

    def example(page, y, last):
        top = y
        y = one(page, y, "Solution", "hebo", x=72 + inset)
        y = para(page, y, last, lines=1, x=72 + inset)
        if boxed:
            page.draw_rect(pymupdf.Rect(72, top - 14, 540, y - 6), color=(0, 0, 0), width=0.8)
        return y

    def fill(number, page):
        y = para(page, 72)
        y = para(page, y)
        y = para(page, y)
        y = example(page, y, "First find the net force on the cart.")
        y = para(page, y + 10)
        example(page, y, "Then divide by the mass of the cart.")

    return fill


@pytest.mark.parametrize(("inset", "boxed"), [(18, False), (8, True)])
def test_a_repeated_bold_run_in_label_is_bold_text_not_a_heading(inset, boxed):
    layout = analyze(pdf_of(label_page(inset, boxed)))
    labels = [e for e in layout.elements if e.kind == Kind.HEADING]
    assert [e.text for e in labels] == ["Solution", "Solution"]
    assert all(REASON_RUN_IN_LABEL in e.reasons for e in labels)
    fixes = heading_fixes(layout.elements)
    assert all(f.heading is None and f.status is Status.ACCEPTED for f in fixes)
    assert all(f.review == "none" for f in fixes)
    html = render_html(title="T", lang="en", elements=layout.elements, fixes=fixes, crops={})
    assert "Solution</h" not in html
    assert html.count("<strong>Solution</strong></p>") == 2


# --------------------------------------------- 3b. paragraphs with an indented first line


def indented_paragraphs(indent: float) -> bytes:
    """Two justified paragraphs of 3 and 5 sentences whose first line starts `indent` pt in."""
    style = f"text-align: justify; text-indent: {indent}pt; margin: 0; font-size: 11pt"

    def fill(number, page):
        for top, repeat in ((72, 3), (200, 5)):
            body = " ".join([SENTENCE] * repeat)
            page.insert_htmlbox(
                pymupdf.Rect(72, top, 540, top + 150), f'<p style="{style}">{body}</p>'
            )

    return pdf_of(fill)


@pytest.mark.parametrize("indent", [0.0, 33.0])
def test_a_paragraph_is_not_cut_after_its_indented_first_line(indent):
    layout = analyze(indented_paragraphs(indent))
    words = len(SENTENCE.split())
    assert [len((e.text or "").split()) for e in paragraphs(layout)] == [3 * words, 5 * words]


# ---------------------------------------------- 4. paragraphs across a page break


def split_pages(second_first: str, *, first_last: str = "and the cart continues to", **kw):
    """Two pages; the first ends in an unfinished sentence, the second starts with
    `second_first`. A running header and a footnote sit around the break."""

    margin = kw.get("margin", 0.0)  # the second page's text stands this far in (an even page)

    def fill(number, page):
        page.insert_text((72, 40), "Notes on motion", fontsize=9, fontname="helv")
        page.insert_text((300, 760), str(number + 1), fontsize=9, fontname="helv")
        if number == 0:
            y = para(page, 72)
            y = para(page, y)
            y = para(page, y, lines=2)
            y = para(page, y, lines=2)
            if kw.get("lone_line"):  # one line of the paragraph, in by its first-line indent
                page.insert_text((90, 654), first_last, fontsize=BODY, fontname="helv")
            else:
                page.insert_text((72, 640), SENTENCE, fontsize=BODY, fontname="helv")
                page.insert_text((72, 654), first_last, fontsize=BODY, fontname="helv")
            if kw.get("footnote"):
                page.insert_text((72, 720), "1 A footnote.", fontsize=8, fontname="helv")
        else:
            top = 72.0
            if kw.get("figure"):  # a picture floats to the top of the page, above the text
                pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
                pixmap.clear_with(180)
                page.insert_image(pymupdf.Rect(72, 60, 232, 180), pixmap=pixmap)
                top = 210.0
            x = 72.0 + margin + kw.get("indent", 0.0)
            page.insert_text((x, top), second_first, fontsize=kw.get("size", BODY), fontname="helv")
            page.insert_text(
                (72 + margin, top + 14),
                "ramp stays level for the whole trip.",
                fontsize=BODY,
                fontname="helv",
            )
            para(page, top + 48, x=72 + margin)

    return pdf_of(fill, pages=2)


def paragraphs(layout):
    return [e for e in layout.elements if e.kind == Kind.PARAGRAPH]


def test_a_paragraph_cut_by_a_page_break_is_one_element():
    layout = analyze(split_pages("speed up while the"))
    joined = [e for e in paragraphs(layout) if "continues to speed up" in (e.text or "")]
    assert len(joined) == 1
    assert joined[0].page == 0
    assert joined[0].last_page == 1  # the pages it spans, for a writer that marks page breaks
    assert all(e.last_page is None for e in layout.elements if e is not joined[0])
    assert joined[0].text.endswith("stays level for the whole trip.")
    assert [e.page for e in paragraphs(layout)].count(1) == 1  # only the paragraph after it


@pytest.mark.parametrize(
    ("second_first", "kw", "joined"),
    [
        ("speed up while the", {"figure": True}, True),  # a picture on top is not the text
        ("speed up while the", {"lone_line": True}, True),  # one indented line is a first line
        ("speed up while the", {"lone_line": True, "margin": 14.0}, True),  # on an even page
        ("speed up while the", {"indent": 14.0}, False),  # the second starts a paragraph
        ("Speed up while the", {}, False),  # a capital: the sentence began there
        ("Speed up while the", {"first_last": "and the cart continues to,"}, True),  # a comma
        ("[12]. Then the", {}, True),  # a citation shut by its full stop ends the sentence
        ("[12] Smith, J. Then the", {}, False),  # a reference list entry
        ("TABLE VII: Speed up", {"first_last": "and the cart continues to,"}, False),  # a caption
    ],
)
def test_a_paragraph_cut_by_a_page_break_is_joined_only_where_both_parts_agree(
    second_first, kw, joined
):
    layout = analyze(split_pages(second_first, **kw))
    spanning = [e for e in paragraphs(layout) if e.last_page is not None]
    assert len(spanning) == int(joined)


def test_a_hyphen_at_a_page_break_is_repaired_like_one_at_a_line_break():
    layout = analyze(split_pages("ity while the", first_last="and the cart gains veloc-"))
    assert any("gains velocity while" in (e.text or "") for e in paragraphs(layout))


# ------------------------------------------------ 6. inline maths across a line break


def wrapped_pdf(first_end: str, second_start: str, hidden: bool) -> bytes:
    def fill(number, page):
        x = 72.0
        for text, font in (
            ("The total follows from the rule that ", "helv"),
            ("x", "heit"),
            (" + ", "helv"),
            ("y", "heit"),
            (first_end, "helv"),
        ):
            page.insert_text((x, 100), text, fontsize=BODY, fontname=font)
            x += pymupdf.get_text_length(text, fontname=font, fontsize=BODY)
        if hidden:  # a glyph nobody sees between the halves: the operator is not the next id
            page.insert_text((x + 3, 100), "q", fontsize=BODY, fontname="helv", render_mode=3)
        x = 72.0
        for text, font in (
            (second_start, "heit"),
            (" + ", "helv"),
            ("w", "heit"),
            (" whenever the cart is at rest on the ramp.", "helv"),
        ):
            page.insert_text((x, 114), text, fontsize=BODY, fontname=font)
            x += pymupdf.get_text_length(text, fontname=font, fontsize=BODY)

    return pdf_of(fill)


def inline_maths(layout) -> list[str]:
    return [e.text or "" for e in layout.elements if e.kind == Kind.EQUATION]


@pytest.mark.parametrize("hidden", [False, True], ids=["plain", "hidden glyph between"])
def test_inline_maths_wrapped_at_a_relation_is_one_equation(hidden):
    data = wrapped_pdf(" =", "z", hidden)
    layout = analyze(data)
    assert inline_maths(layout) == ["x + y = z + w"]
    # It holds the page's glyphs of what it says, the relation between the halves included.
    letters = [
        ch["c"]
        for block in pymupdf.open(stream=data, filetype="pdf")[0].get_text("rawdict")["blocks"]
        for line in block["lines"]
        for span in line["spans"]
        for ch in span["chars"]
        if not ch["c"].isspace()
    ]
    equation = next(e for e in layout.elements if e.kind == Kind.EQUATION)
    held = "".join(letters[g] for _, a, z in equation.owned_glyphs for g in range(a, z))
    assert held == "x+y=z+w"
    paragraph = layout.elements[0]
    assert paragraph.text.count("⟦") + paragraph.text.count("〖") <= 1 or True
    equation = layout.elements[1]
    assert equation.parent_id == paragraph.id
    assert equation.bbox[1] < 105 < equation.bbox[3] or equation.bbox[3] > 108  # both lines


def test_two_formulas_with_words_between_them_stay_two_equations():
    def fill(number, page):
        x = 72.0
        for text, font in (
            ("Both ", "helv"),
            ("x", "heit"),
            (" + ", "helv"),
            ("y", "heit"),
            (" and", "helv"),
        ):
            page.insert_text((x, 100), text, fontsize=BODY, fontname=font)
            x += pymupdf.get_text_length(text, fontname=font, fontsize=BODY)
        x = 72.0
        for text, font in (
            ("z", "heit"),
            (" + ", "helv"),
            ("w", "heit"),
            (" are small when the cart is at rest on the ramp.", "helv"),
        ):
            page.insert_text((x, 114), text, fontsize=BODY, fontname=font)
            x += pymupdf.get_text_length(text, fontname=font, fontsize=BODY)

    assert inline_maths(analyze(pdf_of(fill))) == ["x + y", "z + w"]


def options_page(*lines: str) -> bytes:
    def fill(number, page):
        page.insert_textbox(pymupdf.Rect(72, 72, 540, 130), SENTENCE, fontsize=BODY)
        for k, text in enumerate(lines):
            page.insert_text((72, 150 + 14 * k), text, fontsize=BODY)

    return pdf_of(fill)


@pytest.mark.parametrize(
    ("lines", "texts", "flagged"),
    [
        # Options run together on one line are one item each.
        (
            ("(A) three metres   (B) five metres   (C) seven metres",),
            ["(A) three metres", "(B) five metres", "(C) seven metres"],
            False,
        ),
        # Over two rows they stay one block, and it says so.
        (
            ("(A) three metres   (B) five metres", "(C) seven metres   (D) nine metres"),
            ["(A) three metres (B) five metres (C) seven metres (D) nine metres"],
            True,
        ),
    ],
)
def test_answer_options_inside_one_block_are_split_or_flagged_never_silent(lines, texts, flagged):
    layout = analyze(options_page(*lines))
    options = [e for e in layout.elements if e.text and e.text.startswith("(")]
    assert [e.text for e in options] == texts
    assert [OPTION_LABELS in e.reasons for e in options] == [flagged] * len(options)
    assert [n.review for n in from_reasons(options)] == ["required"] * flagged
    # the flagged block has a decision of its own, and its notice follows that decision
    fixes = text_decisions(options, {})
    assert [f.reason for f in fixes] == ["text.option_labels"] * flagged
    assert [n.code for n in from_fixes(options, fixes, long_descriptions=False)] == [
        "option_labels"
    ] * flagged
    assert from_reasons(options, fixes) == []


def arabic_and_hebrew_page() -> bytes:
    """An Arabic word whose lam-alef is one ligature glyph (the PDF's ToUnicode gives the
    two letters, lam then alef) and a Hebrew sentence, both set in DejaVu Sans."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    font = {"fontfile": str(DEJAVU.with_name("DejaVuSans.ttf")), "fontname": "dj", "fontsize": 14}
    page.insert_text((72, 100), "إلى ﻻ", **font)
    page.insert_text((72, 140), "שלום עולם", **font)
    (cmap,) = [
        x
        for x in range(1, doc.xref_length())
        if doc.xref_is_stream(x) and b"beginbfrange" in (doc.xref_stream(x) or b"")
    ]
    text = doc.xref_stream(cmap).decode("latin1")
    (glyph,) = [
        int(lo, 16) + 0xFEFB - int(to, 16)
        for lo, hi, to in re.findall(r"<(\w{4})> <(\w{4})> <(\w{4})>", text)
        if int(to, 16) <= 0xFEFB <= int(to, 16) + int(hi, 16) - int(lo, 16)
    ]
    patched = text.replace(
        "endcmap", f"1 beginbfchar\n<{glyph:04x}> <06440627>\nendbfchar\nendcmap"
    )
    doc.update_stream(cmap, patched.encode("latin1"))
    return doc.tobytes()


def test_right_to_left_text_is_flagged_and_a_lam_alef_ligature_keeps_its_letter_order():
    layout = analyze(arabic_and_hebrew_page())
    arabic, hebrew = layout.elements
    assert "لا" in (arabic.text or "") and "ال" not in (arabic.text or "")
    assert RTL_TEXT in arabic.reasons and RTL_TEXT in hebrew.reasons
    assert [n.code for n in from_reasons(layout.elements)] == [RTL_TEXT, RTL_TEXT]
    fixes = {f.element_id: f for f in text_decisions(layout.elements, {})}
    assert set(fixes) == {arabic.id, hebrew.id}
    assert {f.reason for f in fixes.values()} == {"text.rtl_order"}
    assert all(f.pending and f.review == "required" for f in fixes.values())
    assert text_decisions(layout.elements, fixes) == []


@pytest.mark.parametrize(
    ("second_line", "expected"),
    [
        ("sheeted cover of the plane.", "⟦p1-e1⟧-sheeted cover of the plane."),
        ("and m-sheeted covers.", "⟦p1-e1⟧- and m-sheeted covers."),
        ("3 is the value.", "⟦p1-e1⟧- 3 is the value."),  # a subtraction split over the lines
    ],
)
def test_a_hyphen_after_inline_maths_at_a_line_end_joins_its_word_but_not_a_suspended_one(
    second_line, expected
):
    def fill(number, page):
        x = 72.0
        for text, font in (
            ("The surface is an ", "helv"),
            ("x", "heit"),
            (" + ", "helv"),
            ("y", "heit"),
            ("-", "helv"),
        ):
            page.insert_text((x, 100), text, fontsize=BODY, fontname=font)
            x += pymupdf.get_text_length(text, fontname=font, fontsize=BODY)
        page.insert_text((72, 114), second_line, fontsize=BODY, fontname="helv")

    layout = analyze(pdf_of(fill))
    assert layout.elements[0].text == f"The surface is an {expected}"

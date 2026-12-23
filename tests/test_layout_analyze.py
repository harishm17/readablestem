"""layout.analyze on PDFs generated here with PyMuPDF (offline, no course material).

Each test builds the smallest page that exercises one rule (headings, paragraphs and
hyphenation, display and inline maths, figures and captions, columns, running headers,
errors) and asserts the exact elements that come out.
"""

from __future__ import annotations

import logging

import pymupdf
import pytest

from readablestem.core.types import Element, Kind, inline_marker
from readablestem.pipeline.layout import (
    REASON_LARGER_FONT,
    REASON_NUMBERED,
    LayoutError,
    analyze,
    crop,
    heading_levels,
)

BODY = 11.0
PITCH = 15.0  # baseline-to-baseline distance used for body text in these pages


def write(page: pymupdf.Page, x: float, y: float, rows: list[str], **kw) -> float:
    """Insert one text row per string; return the baseline after the last row."""
    size = kw.pop("fontsize", BODY)
    pitch = kw.pop("pitch", PITCH * size / BODY)
    for row in rows:
        page.insert_text((x, y), row, fontsize=size, **kw)
        y += pitch
    return y


def one_page(fill, **save) -> bytes:
    doc = pymupdf.open()
    fill(doc.new_page(width=612, height=792))
    return doc.tobytes(**save)


def texts(elements: list[Element], kind: Kind | None = None) -> list[str]:
    return [e.text or "" for e in elements if kind is None or e.kind == kind]


def red_pixmap(width: int = 64, height: int = 48) -> pymupdf.Pixmap:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pixmap.set_rect(pixmap.irect, (200, 40, 40))
    return pixmap


# ---------------------------------------------------------------- headings and text


def test_headings_and_paragraphs_in_reading_order():
    def fill(page):
        page.insert_text((72, 80), "Chapter 3 Forces", fontsize=22, fontname="hebo")
        page.insert_text((72, 120), "3.1 Newton's First Law", fontsize=16, fontname="hebo")
        y = write(
            page,
            72,
            150,
            [
                "An object keeps its velocity unless a net force acts on it. This",
                "tendency is called inertia, and the mass of an object measures how",
                "much inertia it has.",
            ],
        )
        page.insert_text((72, y + 12), "Inertia in Daily Life", fontsize=13, fontname="hebo")
        write(page, 72, y + 36, ["Passengers lurch forward when a bus brakes suddenly."])

    layout = analyze(one_page(fill))
    assert [(e.kind, e.text) for e in layout.elements] == [
        (Kind.HEADING, "Chapter 3 Forces"),
        (Kind.HEADING, "3.1 Newton's First Law"),
        (
            Kind.PARAGRAPH,
            "An object keeps its velocity unless a net force acts on it. This tendency is "
            "called inertia, and the mass of an object measures how much inertia it has.",
        ),
        (Kind.HEADING, "Inertia in Daily Life"),
        (Kind.PARAGRAPH, "Passengers lurch forward when a bus brakes suddenly."),
    ]
    assert [e.id for e in layout.elements] == [f"p1-e{i}" for i in range(5)]
    assert [e.order for e in layout.elements] == list(range(5))
    headings = [e for e in layout.elements if e.kind == Kind.HEADING]
    levels = heading_levels(layout.elements)
    assert [levels[h.id] for h in headings] == [1, 2, 3]
    assert all(REASON_LARGER_FONT in h.reasons and h.bold for h in headings)
    assert REASON_NUMBERED in headings[0].reasons and REASON_NUMBERED in headings[1].reasons
    assert headings[0].font_size == 22.0 and layout.elements[2].font_size == BODY
    assert layout.title == "Chapter 3 Forces"  # no metadata title: first level-1 heading
    assert (layout.page_count, layout.pages, layout.page_sizes) == (1, [0], [(612.0, 792.0)])


# ---------------------------------------------------------------- display equations


def fraction_page(page: pymupdf.Page) -> None:
    write(page, 72, 100, ["Average speed is the distance travelled divided by the time:"])
    page.insert_text((280, 144), "v =", fontsize=12)
    page.insert_text((306, 136), "d", fontsize=12)
    page.draw_line((302, 140), (316, 140), width=0.6)
    page.insert_text((306, 153), "t", fontsize=12)
    write(page, 72, 185, ["Speed is measured in metres per second in the SI system."])


def test_vector_fraction_bar_ties_numerator_and_denominator_into_one_display_equation():
    elements = analyze(one_page(fraction_page)).elements
    assert [e.kind for e in elements] == [Kind.PARAGRAPH, Kind.EQUATION, Kind.PARAGRAPH]
    equation = elements[1]
    assert equation.display == "block" and equation.parent_id is None
    assert equation.text == "d v = t"  # reading order of the three rows: d, "v =", t
    assert "fraction bar" in equation.reasons and "3 lines merged" in equation.reasons
    x0, y0, x1, y1 = equation.bbox
    assert x0 <= 280.5 and x1 >= 316 and y0 <= 128 and y1 >= 152  # covers d, bar and t
    assert equation.score is not None and equation.score >= 0.5
    assert not any(" d " in t or t.endswith(" t") for t in texts(elements, Kind.PARAGRAPH))
    assert not equation.ink_near  # its own fraction bar is no drawing


def test_a_display_equation_with_a_drawn_shape_against_it_records_the_ink():
    def fill(page):
        fraction_page(page)
        page.draw_polyline([(318, 152), (338, 152), (328, 134), (318, 152)], width=0.8)

    equation = next(e for e in analyze(one_page(fill)).elements if e.kind == Kind.EQUATION)
    assert equation.ink_near


def test_which_drawn_things_make_an_equation_box_a_drawings_label():
    """A drawing within a text height of the box counts (a label stands a few points off its
    vertex or axis); a background, a rule along the box and the box's own frame do not."""
    square = pymupdf.Rect

    def triangle_6pt_right(page):
        page.draw_polyline([(322, 152), (352, 152), (337, 126), (322, 152)], width=0.8)

    def axis_ending_8pt_left(page):
        page.draw_line((180, 140), (272, 140), width=0.8)

    cases = {
        # drawings: ink
        "vertex label": (triangle_6pt_right, True),
        "axis label": (axis_ending_8pt_left, True),
        # not drawings: a page colour, a shaded or called-out box round the box, the box's own
        # frame, a header or table rule and an underline along it, a margin bar, a page border
        "page colour": (
            lambda p: p.draw_rect(p.rect, color=None, fill=(0.85, 0.9, 1), overlay=False),
            False,
        ),
        "callout": (
            lambda p: p.draw_rect(
                square(60, 115, 540, 165), color=(0,) * 3, fill=(0.95,) * 3, overlay=False
            ),
            False,
        ),
        "frame": (lambda p: p.draw_rect(square(270, 120, 325, 160), color=(0,) * 3), False),
        "underline": (lambda p: p.draw_line((278, 154), (330, 154), width=0.5), False),
        "rule at its foot, ending short": (
            lambda p: p.draw_line((200, 153), (272, 153), width=0.5),
            False,
        ),
        "margin bar": (lambda p: p.draw_line((278, 100), (278, 200), width=1), False),
    }
    for name, (ink, expected) in cases.items():

        def fill(page, ink=ink):
            fraction_page(page)
            ink(page)

        equation = next(e for e in analyze(one_page(fill)).elements if e.kind == Kind.EQUATION)
        assert equation.ink_near is expected, name


def picture(rect: pymupdf.Rect) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), 0)
    pix.set_rect(pix.irect, (40, 90, 160))
    return pix.tobytes("png")


def test_the_reach_of_a_label_is_one_text_height_of_its_characters_not_its_box():
    """A one-line label (a box 8 points tall, 12 point type) lies a text height from its
    drawing: a picture 10 points off is its figure, as is a vertex of a rectangle drawn as four
    lines and a short stroke beside it; a merged three-line box does not reach 26 points to a
    figure's caption; a shaded strip round a sentence-wide box, a rule along it and a table's
    rules round it are no drawing."""

    def label_page(page):
        write(page, 72, 100, ["The forces on the block are shown in the diagram below here."])
        page.insert_text((280, 200), "F = m a", fontsize=12, fontname="tiit")
        write(page, 72, 300, ["The block stays at rest because the forces on it are balanced."])

    def pic(rect):
        return lambda p: p.insert_image(pymupdf.Rect(*rect), stream=picture(pymupdf.Rect(*rect)))

    def rectangle_of_lines(page):  # the label stands 4 points off the corner of four strokes
        for a, b in [
            ((323, 140), (403, 140)),
            ((403, 140), (403, 188)),
            ((403, 188), (323, 188)),
            ((323, 188), (323, 140)),
        ]:
            page.draw_line(a, b)

    cases = {
        "picture 10 pt to the right": (pic((329, 150, 419, 230)), True),
        "picture 10 pt under": (pic((260, 210, 360, 280)), True),
        "corner of a rectangle drawn as lines": (rectangle_of_lines, True),
        "20 pt stroke 3 pt above its corner": (
            lambda p: p.draw_line((321, 189), (341, 189), width=0.5),
            True,
        ),
        "stroke up to its top, 2 pt to the right": (
            lambda p: p.draw_line((321.5, 172), (321.5, 192), width=0.5),
            True,
        ),
        "shaded strip round the box": (
            lambda p: p.draw_rect(
                pymupdf.Rect(250, 186, 350, 206), color=None, fill=(0.9,) * 3, overlay=False
            ),
            False,
        ),
        "table rules round the cell": (
            lambda p: (
                [p.draw_line((72, y), (540, y), width=0.5) for y in (189, 203)]
                + [p.draw_line((x, 189), (x, 203), width=0.5) for x in (72, 270, 540)]
            ),
            False,
        ),
    }
    for name, (ink, expected) in cases.items():

        def fill(page, ink=ink):
            label_page(page)
            ink(page)

        equation = next(e for e in analyze(one_page(fill)).elements if e.kind == Kind.EQUATION)
        assert equation.ink_near is expected, name

    def under_a_caption(page):  # the fraction 4 points under the caption, 16 from the picture
        write(page, 72, 60, ["Average speed is the distance travelled divided by the time."])
        page.insert_image(pymupdf.Rect(220, 70, 380, 140), stream=picture(pymupdf.Rect(0, 0, 1, 1)))
        page.insert_text((220, 152), "Figure 1: the cart on its track", fontsize=10)
        page.insert_text((280, 173), "v =", fontsize=12)
        page.insert_text((306, 165), "d", fontsize=12)
        page.draw_line((302, 169), (316, 169), width=0.6)
        page.insert_text((306, 182), "t", fontsize=12)
        write(page, 72, 220, ["Speed is measured in metres per second in the SI system."])

    equation = next(
        e for e in analyze(one_page(under_a_caption)).elements if e.kind == Kind.EQUATION
    )
    assert not equation.ink_near


# ---------------------------------------------------------------- inline maths


def html_page(html: str):
    def fill(page):
        page.insert_htmlbox(pymupdf.Rect(72, 72, 540, 300), html)

    return one_page(fill)


def test_inline_maths_becomes_child_equations_with_markers_in_the_paragraph():
    layout = analyze(
        html_page(
            "<p>The speed is <i>v</i> = <i>d</i>/<i>t</i>, and the <i>average</i> speed uses "
            "\u0394<i>x</i> over the whole trip.</p>"
        )
    )
    paragraph, first, second = layout.elements
    assert paragraph.kind == Kind.PARAGRAPH
    assert paragraph.text == (
        f"The speed is {inline_marker(first.id)}, and the average speed uses "
        f"{inline_marker(second.id)} over the whole trip."
    )
    assert (first.id, second.id) == ("p1-e1", "p1-e2")
    for child, text in ((first, "v = d/t"), (second, "\u0394x")):
        assert child.kind == Kind.EQUATION and child.display == "inline"
        assert child.parent_id == paragraph.id and child.text == text
        assert child.order == paragraph.order + (1 if child is first else 2)
    assert first.reasons == ["italic variable with operator"]
    assert second.reasons == ["math font or symbol"]  # Greek capital delta
    px0, py0, px1, py1 = paragraph.bbox
    for child in (first, second):
        x0, y0, x1, y1 = child.bbox
        assert px0 <= x0 < x1 <= px1 and py0 <= y0 < y1 <= py1


# ---------------------------------------------------------------- figures


@pytest.mark.parametrize("caption_above", [False, True])
def test_raster_figure_gets_the_nearby_caption(caption_above):
    def fill(page):
        write(page, 72, 90, ["The block in the photograph below is at rest on a table."])
        page.insert_image(pymupdf.Rect(150, 130, 350, 280), pixmap=red_pixmap())
        caption_y = 120 if caption_above else 296
        page.insert_text((150, caption_y), "Figure 1: A red block on a table.", fontsize=10)
        write(page, 72, 330, ["Nothing pushes the block, so it does not move at all."])

    elements = analyze(one_page(fill)).elements
    assert [e.kind for e in elements] == [Kind.PARAGRAPH, Kind.FIGURE, Kind.PARAGRAPH]
    figure = elements[1]
    assert figure.caption == "Figure 1: A red block on a table."
    assert figure.bbox == (150.0, 130.0, 350.0, 280.0)
    assert figure.reasons == ["raster image"] and figure.text is None
    assert not any("Figure 1" in t for t in texts(elements))


def test_tiny_images_and_full_page_backgrounds_are_not_figures():
    def fill(page):
        page.insert_image(page.rect, pixmap=red_pixmap(100, 100))  # background
        page.insert_image(pymupdf.Rect(72, 100, 84, 112), pixmap=red_pixmap(16, 16))  # bullet
        page.insert_image(pymupdf.Rect(72, 200, 82, 210), pixmap=red_pixmap(40, 40))  # icon
        # At least one line of text (page_type.TEXT_MIN visible characters): a full-page
        # picture with less on it is a picture of a page (tests/test_page_types.py).
        write(page, 90, 110, ["A page with only decorative images on it, and a line of text."])

    elements = analyze(one_page(fill)).elements
    assert [e.kind for e in elements] == [Kind.PARAGRAPH]


# ---------------------------------------------------------------- columns and margins


LEFT = [
    [
        "Column A one. A ball thrown sideways",
        "keeps its sideways speed while it",
        "falls under gravity.",
    ],
    ["Column A two. Its path is a curve", "called a parabola, the same shape", "for every throw."],
]
RIGHT = [
    [
        "Column B one. The time in the air",
        "depends only on the height and",
        "not on the sideways speed.",
    ],
    ["Column B two. A faster throw lands", "further away but at the same time", "as a slower one."],
]


def two_column_page(page: pymupdf.Page) -> None:
    page.insert_text((72, 80), "2.5 Projectile Motion", fontsize=16, fontname="hebo")
    for x, column in ((72, LEFT), (320, RIGHT)):
        y = 120.0
        for paragraph in column:
            y = write(page, x, y, paragraph, fontsize=10) + 8
    write(
        page,
        72,
        260,
        [
            "Summary row one spans the full width of the page, below both of the columns above,",
            "and it is read last.",
        ],
        fontsize=10,
    )


def test_two_columns_read_left_then_right_with_full_width_items_around_them():
    elements = analyze(one_page(two_column_page)).elements
    starts = [(e.text or "")[:13] for e in elements]
    assert starts == [
        "2.5 Projectil",
        "Column A one.",
        "Column A two.",
        "Column B one.",
        "Column B two.",
        "Summary row o",
    ]
    assert elements[-1].text.endswith("columns above, and it is read last.")


def running_pages(count: int) -> bytes:
    doc = pymupdf.open()
    for number in range(1, count + 1):
        page = doc.new_page(width=612, height=792)
        page.insert_text((200, 36), "Physics 101 - Week 3 Notes", fontsize=9)
        page.insert_text((280, 770), f"Page {number} of {count}", fontsize=9)
        write(page, 72, 120, [f"Body text that is different on page {number} of this handout."])
        write(page, 72, 300, ["Key idea: forces change motion."])  # repeats, but not a margin
    return doc.tobytes()


def test_running_headers_footers_and_page_numbers_are_dropped():
    layout = analyze(running_pages(4))
    assert texts(layout.elements) == [
        line
        for number in range(1, 5)
        for line in (
            f"Body text that is different on page {number} of this handout.",
            "Key idea: forces change motion.",
        )
    ]
    assert [e.page for e in layout.elements] == [0, 0, 1, 1, 2, 2, 3, 3]
    assert [e.id for e in layout.elements[:3]] == ["p1-e0", "p1-e1", "p2-e0"]


SETUPS = ["spring", "pulley", "ramp"]


@pytest.mark.parametrize("pages", [2, 3])
def test_a_head_in_the_tenth_to_fourteenth_percent_and_a_foot_number_in_the_series_are_dropped(
    pages,
):
    # A few chosen pages of a longer file (the odd page has no mate of its side) with a small
    # head at 11%, a different small note on each page a line below it that is no head (its
    # words do not repeat: on two pages it is the same height and size on both), and a foot
    # number set in the body's type a line from the text above it.
    doc = pymupdf.open()
    for index in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((230, 92), "Notes on forces and motion", fontsize=8)
        page.insert_text((72, 106), f"Note: assume the {SETUPS[index]}.", fontsize=8)
        write(page, 72, 140, [f"Body text of page {index + 1} stands here."])
        write(page, 72, 710, ["Review the key idea."])  # set as the body: it stays
        page.insert_text((300, 725), str(41 + index), fontsize=BODY)
    assert texts(analyze(doc.tobytes()).elements) == [
        line
        for index in range(pages)
        for line in (
            f"Note: assume the {SETUPS[index]}.",
            f"Body text of page {index + 1} stands here.",
            "Review the key idea.",
        )
    ]


@pytest.mark.parametrize(
    ("lines", "read"),
    [
        (["150"], ["150"]),
        (["mild"], ["mild"]),
        (["civil"], ["civil"]),
        (["150", "9", "42"], ["150", "9", "42"]),  # answers: they do not count up
        (["12", "15", "18"], ["12", "15", "18"]),  # nor do these, by one a page
        (["2001", "2002", "2003"], ["2001", "2002", "2003"]),  # years
        (["Show all work."] * 3, ["Show all work."]),  # set as the body: read once
    ],
)
@pytest.mark.parametrize("y", [40, 770])
def test_a_line_at_the_edge_of_a_page_is_dropped_only_when_other_pages_show_it(lines, read, y):
    # One page alone proves nothing: the last line of a page may be an answer.
    doc = pymupdf.open()
    for index, line in enumerate(lines):
        page = doc.new_page(width=612, height=792)
        write(page, 72, 300, [f"The body of the {SETUPS[index]} page stands here."])
        page.insert_text((72, y), line, fontsize=BODY)
    out = texts(analyze(doc.tobytes()).elements)
    assert [t for t in out if "body" not in t] == read
    assert len(out) == len(lines) + len(read)


def test_the_page_number_of_a_one_page_file_stands_alone_after_its_text():
    def fill(page):
        write(page, 72, 700, ["The last sentence of this page goes on and has no"])
        page.insert_text((300, 760), "1", fontsize=BODY)

    assert texts(analyze(one_page(fill)).elements) == [
        "The last sentence of this page goes on and has no",
        "1",
    ]


@pytest.mark.parametrize(
    "numbers",
    [
        [(770, 7), (40, 8), (40, 9), (40, 10)],  # the first page of a chapter has it at the foot
        [(770, n) for n in (*range(1, 26), 1, 2, 3)],  # a supplement starts again at 1
    ],
)
def test_a_page_number_that_moves_or_starts_again_is_still_one(numbers):
    doc = pymupdf.open()
    for y, number in numbers:
        page = doc.new_page(width=612, height=792)
        write(page, 72, 300, ["The body of the page stands here."])
        page.insert_text((300, y), str(number), fontsize=BODY)
    out = texts(analyze(doc.tobytes()).elements)
    assert out == ["The body of the page stands here."] * len(numbers)


@pytest.mark.parametrize(
    ("y", "row", "size", "stays"),
    [
        (770, [(60, "Institute of Physics"), (300, "{}"), (420, "Fall 2003")], 8, False),
        (770, [(280, "Handout-{}")], BODY, False),
        (40, [(72, "Problem {}")], BODY, True),  # it may be the label of a question
    ],
    ids=["between two feet", "in a foot set as the body", "in a line at the top"],
)
def test_a_number_that_counts_up_takes_its_foot_with_it(y, row, size, stays):
    doc = pymupdf.open()
    for number in range(1, 5):
        page = doc.new_page(width=612, height=792)
        write(page, 72, 300, ["The body of the page stands here."])
        for x, text in row:
            page.insert_text((x, y), text.format(number), fontsize=size)
    out = texts(analyze(doc.tobytes()).elements)
    left = [t for t in out if "body" not in t]
    assert left == ([f"Problem {n}" for n in range(1, 5)] if stays else [])


def test_a_superscript_digit_alone_at_the_foot_is_not_a_page_number():
    # "²".isdigit() is True and int("²") raises: layout used to give the page up.
    def fill(page):
        write(page, 72, 100, ["Body text of the page stands here."])
        page.insert_text((300, 700), "²", fontsize=9)

    assert "Body text of the page stands here." in texts(analyze(one_page(fill)).elements)


@pytest.mark.parametrize("turn", [90, 270])
def test_a_page_saved_sideways_with_no_rotate_is_read_as_the_page_it_shows(turn):
    # A landscape page printed to PDF: every line runs up (or down) the page and /Rotate is 0.
    # It is turned before it is read, so the title is the heading above its paragraph and a
    # crop shows it upright; a short label set sideways on an upright page turns nothing.
    title = "Results of the second experiment"
    body = [
        "The measured values agree with the model within the error of the instrument.",
        "Each run was repeated three times and the mean of the three is reported.",
    ]
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, (size, line) in enumerate([(20, title), (12, body[0]), (12, body[1])]):
        at = (90 + 26 * i, 760) if turn == 90 else (500 - 26 * i, 80)
        page.insert_text(at, line, fontsize=size, rotate=turn)
    pdf = doc.tobytes()

    out = analyze(pdf)
    assert [(e.kind, e.text) for e in out.elements] == [
        (Kind.HEADING, title),
        (Kind.PARAGRAPH, " ".join(body)),
    ]
    assert out.page_sizes == [(842.0, 595.0)]
    assert crop(pdf, out.elements[0]).startswith(b"\x89PNG")
    shown = pymupdf.Pixmap(crop(pdf, out.elements[0]))
    assert shown.width > 5 * shown.height  # a one-line title, upright

    upright = pymupdf.open()
    plain = upright.new_page(width=595, height=842)
    write(plain, 72, 100, ["An upright page whose body text runs along its lines, as usual."] * 3)
    plain.insert_text((30, 600), "Axis label", fontsize=9, rotate=90)
    assert analyze(upright.tobytes()).page_sizes == [(595.0, 842.0)]


# ---------------------------------------------------------------- document properties


def test_page_selection_is_sorted_and_ids_follow_page_numbers():
    doc = pymupdf.open()
    for number in range(3):
        write(doc.new_page(width=500, height=700), 72, 100, [f"Text on page {number + 1}."])
    layout = analyze(doc.tobytes(), pages=[2, 0, 2], max_pages=2)
    assert layout.pages == [0, 2] and layout.page_count == 3
    assert layout.page_sizes == [(500.0, 700.0), (500.0, 700.0)]
    assert [(e.id, e.page, e.order, e.text) for e in layout.elements] == [
        ("p1-e0", 0, 0, "Text on page 1."),
        ("p3-e0", 2, 1, "Text on page 3."),
    ]


# ---------------------------------------------------------------- errors


def test_password_protected_pdf_is_refused_but_owner_only_protection_is_fine():
    secret = one_page(
        lambda p: write(p, 72, 100, ["Private lecture text."]),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="user",
        owner_pw="owner",
    )
    with pytest.raises(LayoutError) as exc:
        analyze(secret)
    assert exc.value.code == "encrypted"
    assert "Private" not in str(exc.value)

    restricted = one_page(
        lambda p: write(p, 72, 100, ["Readable lecture text."]),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner",
        permissions=0,
    )
    assert texts(analyze(restricted).elements) == ["Readable lecture text."]


def test_analysis_logs_nothing_about_the_document(caplog):
    caplog.set_level(logging.DEBUG)
    analyze(one_page(lambda p: write(p, 72, 100, ["Confidential student feedback here."])))
    assert not [r for r in caplog.records if r.name.startswith("readablestem")]
    assert "Confidential" not in caplog.text

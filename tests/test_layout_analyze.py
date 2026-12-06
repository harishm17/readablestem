"""layout.analyze on PDFs generated here with PyMuPDF (offline, no course material).

Each test builds the smallest page that exercises one rule (headings, paragraphs and
hyphenation, display and inline maths, figures and captions, columns, running headers,
errors) and asserts the exact elements that come out.
"""

from __future__ import annotations

import logging
import unicodedata
from pathlib import Path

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
from readablestem.pipeline.output_chars import GAP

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


def test_long_runs_of_large_text_and_bold_sentences_inside_paragraphs_are_not_headings():
    def fill(page):
        y = write(
            page,
            72,
            90,
            [
                "This opening text is printed large on purpose.",
                "It runs over four lines, which is too long for",
                "any heading, so it has to stay a paragraph even",
                "though its font is bigger than the body text.",
            ],
            fontsize=16,
        )
        y = write(page, 72, y + 20, ["Body text continues here in the normal size of eleven."])
        page.insert_text(
            (72, y),
            "and this entire line happens to be bold for emphasis",
            fontsize=BODY,
            fontname="hebo",
        )
        write(page, 72, y + PITCH, ["before the sentence ends in plain type again."])
        write(page, 72, y + 80, ["More body text so that eleven points is the body size here."])

    elements = analyze(one_page(fill)).elements
    assert [e.kind for e in elements] == [Kind.PARAGRAPH] * 3
    assert elements[1].text == (
        "Body text continues here in the normal size of eleven. and this entire line happens "
        "to be bold for emphasis before the sentence ends in plain type again."
    )


def test_a_bare_chapter_number_above_the_title_joins_it():
    def fill(page):
        page.insert_text((72, 90), "4", fontsize=36, fontname="hebo")
        page.insert_text((72, 130), "Energy and Work", fontsize=24, fontname="hebo")
        write(page, 72, 170, ["Work is done when a force moves its point of application."])

    elements = analyze(one_page(fill)).elements
    assert [(e.kind, e.text) for e in elements] == [
        (Kind.HEADING, "4 Energy and Work"),
        (Kind.PARAGRAPH, "Work is done when a force moves its point of application."),
    ]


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
        "shaded box": (
            lambda p: p.draw_rect(
                square(60, 115, 540, 165), color=None, fill=(0.9,) * 3, overlay=False
            ),
            False,
        ),
        "callout": (
            lambda p: p.draw_rect(
                square(60, 115, 540, 165), color=(0,) * 3, fill=(0.95,) * 3, overlay=False
            ),
            False,
        ),
        "frame": (lambda p: p.draw_rect(square(270, 120, 325, 160), color=(0,) * 3), False),
        "rule under": (lambda p: p.draw_line((72, 154.5), (540, 154.5), width=0.5), False),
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
        "header rule over its width": (
            lambda p: p.draw_line((72, 205), (540, 205), width=0.5),
            False,
        ),
        "underline": (lambda p: p.draw_line((279, 202), (320, 202), width=0.5), False),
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


def test_a_relation_inside_a_typed_web_address_is_not_an_inline_equation():
    layout = analyze(
        html_page(
            "<p>Video: https://www.youtube.com/watch?v=C-uekD6VTIQ</p>"
            "<p>The speed is <i>v</i> = <i>d</i>/<i>t</i> on the road.</p>"
        )
    )
    paragraphs = [e for e in layout.elements if e.kind == Kind.PARAGRAPH]
    assert "https://www.youtube.com/watch?v=C-uekD6VTIQ" in paragraphs[0].text
    assert [e.text for e in layout.elements if e.kind == Kind.EQUATION] == ["v = d/t"]


def test_a_greek_sentence_is_prose_and_a_lone_greek_letter_is_still_maths():
    greek = analyze(
        html_page("<p>Δυνάμεις είναι η επιστήμη της κίνησης των σωμάτων και των δυνάμεων.</p>")
    ).elements
    assert [e.kind for e in greek] == [Kind.PARAGRAPH]  # one paragraph, no equation
    assert "είναι η επιστήμη" in greek[0].text
    english = analyze(html_page("<p>The angle \u03b8 is small and the force is large today.</p>"))
    assert [e.text for e in english.elements if e.kind == Kind.EQUATION] == ["\u03b8"]
    # Two Greek letters alone in an English line are two symbols, not a word.
    pair = analyze(
        html_page("<p>The change \u0394\u03b8 is small and the force is large today.</p>")
    )
    assert [e.text for e in pair.elements if e.kind == Kind.EQUATION] == ["\u0394\u03b8"]


def test_lines_of_chinese_japanese_and_thai_join_without_a_space():
    def fill(page):
        page.insert_htmlbox(
            pymupdf.Rect(72, 72, 190, 300),
            "<p>植物は光合成によって酸素が放出されることを学びました。看起来很好。同学们都很开心。</p>",
        )

    data = one_page(fill)
    assert len(pymupdf.open(stream=data)[0].get_text().splitlines()) > 2  # it wrapped
    paragraph = analyze(data).elements[0]
    assert " " not in paragraph.text
    assert "酸素が放出" in paragraph.text and "看起来" in paragraph.text


def test_code_option_dashes_and_markup_are_not_maths():
    def fill(page):
        page.insert_text((72, 100), "x = 5", fontsize=BODY, fontname="cour")  # code listing
        page.insert_text((72, 115), "y = x + 1", fontsize=BODY, fontname="cour")
        page.insert_htmlbox(
            pymupdf.Rect(72, 140, 540, 200),
            "<p>Run the tool with \u2212v for verbose output and \u2212q to stop.</p>"
            "<p>The element &lt;a&gt;&lt;b/&gt;&lt;/a&gt; nests b inside a for this example.</p>",
        )

    elements = analyze(one_page(fill)).elements
    assert {e.kind for e in elements} == {Kind.PARAGRAPH}  # no equation of any kind
    assert texts(elements)[0] == "x = 5\ny = x + 1"  # the code rows stay text, one per line
    prose = " ".join(texts(elements)[1:])
    assert "Run the tool with \u2212v for verbose output and \u2212q to stop." in prose
    assert "The element <a><b/></a> nests b inside a for this example." in prose


def test_a_wide_table_rule_next_to_a_short_cell_is_not_a_fraction_bar():
    def fill(page):
        write(page, 72, 100, ["Offsets in the table below are counted in bytes from the start."])
        page.draw_line((72, 140), (540, 140), width=0.5)
        page.insert_text((300, 152), ">4", fontsize=BODY)
        page.draw_line((72, 158), (540, 158), width=0.5)

    elements = analyze(one_page(fill)).elements
    assert [(e.kind, e.text) for e in elements] == [
        (Kind.PARAGRAPH, "Offsets in the table below are counted in bytes from the start."),
        (Kind.PARAGRAPH, ">4"),
    ]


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


def test_a_ruled_table_with_a_tick_icon_is_not_a_figure():
    def fill(page):
        for y in (100, 120, 140, 160):
            page.draw_line((72, y), (400, y), width=0.5)
        for x in (72, 236, 400):
            page.draw_line((x, 100), (x, 160), width=0.5)
        for y, (name, value) in zip(
            (114, 134, 154), (("Mass", "2 kg"), ("Speed", "3 m/s"), ("Checked", "")), strict=True
        ):
            write(page, 78, y, [name])
            if value:
                write(page, 242, y, [value])
        page.draw_polyline([(244, 150), (248, 155), (256, 144)], color=(0, 0.5, 0))  # tick

    elements = analyze(one_page(fill)).elements
    assert not [e for e in elements if e.kind == Kind.FIGURE]
    assert "Checked" in " ".join(texts(elements))


def test_content_outside_the_crop_box_is_ignored_and_figures_are_clipped_to_the_page():
    def fill(page):
        page.insert_text((72, 40), "Hidden above the crop box.", fontsize=11)
        write(page, 100, 300, ["Visible body text inside the crop box."])
        page.draw_rect(pymupdf.Rect(20, 600, 120, 680), color=(0, 0, 0), fill=(0, 0, 0))
        page.draw_rect(pymupdf.Rect(570, 300, 600, 360), color=(0, 0, 0), fill=(0, 0, 0))
        page.set_cropbox(pymupdf.Rect(50, 100, 562, 692))

    layout = analyze(one_page(fill))
    assert layout.page_sizes == [(512.0, 592.0)]
    paragraph, figure = layout.elements
    assert paragraph.text == "Visible body text inside the crop box."
    assert figure.bbox == (0.0, 500.0, 70.0, 580.0)  # the part inside the crop box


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


TOPICS = ["motion", "force", "energy", "momentum", "gravity", "waves", "heat", "light"]


def book_pages(count: int) -> bytes:
    """Running heads as a book sets them: the left page's holds its number and the chapter,
    the right page's the section and its number, and the chapter changes part way through.
    Every page also has a body line close under the head, a number in the footer, the
    headings "Solution" and "Example" in the same place, and at its foot a note in small type
    whose words change (a footnote, a slide's source line): at one height on every page like
    a running foot, but part of the page."""
    doc = pymupdf.open()
    for number in range(1, count + 1):
        page = doc.new_page(width=612, height=792)
        chapter = 1 if number <= count // 2 else 2
        if number % 2:
            page.insert_text((72, 62), f"{number}   Chapter {chapter} Motion", fontsize=8)
        else:
            page.insert_text((330, 62), f"{chapter}.{number} Section {number} title", fontsize=8)
        write(page, 72, 82, [f"This page opens with {TOPICS[number - 1]}, under its head."])
        page.insert_text((72, 300), "Solution", fontsize=12, fontname="hebo")
        write(page, 72, 320, [f"Worked answer {number}."])
        page.insert_text((72, 400), "Example", fontsize=12, fontname="hebo")
        write(page, 72, 420, [f"Worked example {number}."])
        page.insert_text((72, 735), f"Source: lecture notes on {TOPICS[number - 1]}.", fontsize=8)
        page.insert_text((300, 760), str(number), fontsize=8)
    return doc.tobytes()


def test_alternating_running_heads_whose_text_changes_are_dropped_and_repeated_headings_stay():
    layout = analyze(book_pages(8))
    assert texts(layout.elements) == [
        line
        for number in range(1, 9)
        for line in (
            f"This page opens with {TOPICS[number - 1]}, under its head.",
            "Solution",
            f"Worked answer {number}.",
            "Example",
            f"Worked example {number}.",
            f"Source: lecture notes on {TOPICS[number - 1]}.",
        )
    ]


def test_margin_repetition_is_judged_on_neighbouring_pages_when_one_page_is_analysed():
    layout = analyze(running_pages(4), pages=[2])
    assert texts(layout.elements) == [
        "Body text that is different on page 3 of this handout.",
        "Key idea: forces change motion.",
    ]
    assert layout.elements[0].id == "p3-e0" and layout.elements[0].order == 0


def test_a_single_page_keeps_unrepeated_margin_text_but_drops_the_page_number():
    def fill(page):
        page.insert_text((72, 36), "Draft handout for discussion", fontsize=9)
        write(page, 72, 120, ["The only body paragraph on this page."])
        page.insert_text((300, 770), "7", fontsize=9)

    assert texts(analyze(one_page(fill)).elements) == [
        "Draft handout for discussion",
        "The only body paragraph on this page.",
    ]


def test_the_stamp_up_the_side_of_a_papers_first_page_is_not_read_between_its_paragraphs():
    # The line arXiv prints up the left margin of a first page stands on that page only, so
    # nothing repeats; it was read as a paragraph between two of the text's. Controls on the
    # same page: an upright line that is a stamp's words whole (the last line of a
    # reference), and another turned line at the edge (the title of an axis), are the
    # page's own. The stamp still says how the paper spells its subject, for a line of the
    # text that breaks inside it.
    stamp = "arXiv:2403.06391v1 [physics.ed-ph] 10 Mar 2024"
    cited = "arXiv:2301.00017v1 [math.PR] 2 Jan 2023"
    body = [
        "The first paragraph of the paper says what the problem is and why it matters to us.",
        "The last paragraph, lower on the page, says what the paper shows about it.",
    ]

    def fill(page):
        page.insert_text((72, 100), "A title for the paper", fontsize=18, fontname="hebo")
        for y, line in zip((250, 480), body, strict=True):
            page.insert_text((72, y), line, fontsize=BODY)
        write(page, 72, 365, ["[4] A. Author, An earlier paper on the same subject,", cited])
        write(page, 72, 600, ["The method is set out in full in arXiv:2007.14833 [physics.ed-",
                              "ph], which this paper follows step by step."])  # fmt: skip
        page.insert_text((36, 580), stamp, fontsize=20, rotate=90, color=(0.5, 0.5, 0.5))
        page.insert_text((590, 700), "Speed in metres per second", fontsize=BODY, rotate=90)

    said = texts(analyze(one_page(fill)).elements)
    assert stamp not in said
    assert [line for line in said if line in body] == body
    assert "Speed in metres per second" in said
    assert f"[4] A. Author, An earlier paper on the same subject, {cited}" in said
    assert any("arXiv:2007.14833 [physics.ed-ph], which" in line for line in said)


@pytest.mark.parametrize(("head_number", "foot_number"), [("Page 3 of 9", "11 of 14"), ("3", "11")])
def test_a_single_page_cut_from_a_journal_loses_its_head_and_foot_found_by_their_shape(
    head_number, foot_number
):
    # No other page repeats them, but the head stands clear of the text and carries a page
    # number ("Page 3 of 9", or a bare "3" in type smaller than the body), the foot the same;
    # a title line under the head is kept.
    def fill(page):
        page.insert_text((72, 30), "Journal of Rare Diseases 2010", fontsize=8)
        page.insert_text((440, 30), head_number, fontsize=8)
        page.insert_text((72, 41), "http://www.example.org/content/5/1/10", fontsize=8)
        write(page, 72, 120, ["The only body paragraph on this page."])
        page.insert_text((72, 715), "Journal of Rare Diseases", fontsize=8)
        page.insert_text((300, 715), foot_number, fontsize=8)  # 90% down: past the band of drops

    assert texts(analyze(one_page(fill)).elements) == ["The only body paragraph on this page."]


def test_the_name_line_and_the_points_of_a_one_page_quiz_are_not_a_head_or_foot():
    # They stand clear at the edges and end in a number, as a running head does; the number
    # does not say it is a page's, they are set as the body is, and nothing repeats to say so.
    def fill(page):
        page.insert_text((72, 30), "Quiz 3: Limits and continuity", fontsize=BODY)
        page.insert_text((440, 30), "Points:", fontsize=BODY)
        page.insert_text((500, 30), "25", fontsize=BODY)
        write(page, 72, 120, ["The only body paragraph on this page."])
        page.insert_text((72, 715), "Total marks for this paper", fontsize=BODY)
        page.insert_text((500, 715), "50", fontsize=BODY)

    assert " ".join(texts(analyze(one_page(fill)).elements)) == (
        "Quiz 3: Limits and continuity Points: 25 The only body paragraph on this page."
        " Total marks for this paper 50"
    )


def test_the_footnote_above_the_page_number_of_a_one_page_file_is_kept():
    # Set smaller than the body and standing clear above a bare page number, as a foot does; but
    # its first line carries on a sentence from the page before, which a foot's words never do.
    note = "run this analysis, omits observations that are missing data on the variables."

    def fill(page):
        write(
            page,
            72,
            120,
            ["The only body paragraph on this page, set long enough to be the body."] * 3,
        )
        page.insert_text((72, 708), note, fontsize=8)
        page.insert_text((500, 720), "20", fontsize=8)

    assert note in " ".join(texts(analyze(one_page(fill)).elements))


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


@pytest.mark.parametrize(("raw", "expected"), [("(de-DE)", "de-DE"), ("(not a tag!)", "en")])
def test_lang_comes_from_the_catalog(raw, expected):
    doc = pymupdf.open()
    write(doc.new_page(), 72, 100, ["Ein kurzer Satz."])
    doc.xref_set_key(doc.pdf_catalog(), "Lang", raw)
    assert analyze(doc.tobytes()).lang == expected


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


def two_pages() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page()
    return doc.tobytes()


ZERO_PAGES = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
)


def png_bytes() -> bytes:
    return red_pixmap().tobytes("png")


@pytest.mark.parametrize(
    ("make", "kwargs", "code"),
    [
        (lambda: b"", {}, "unreadable"),
        (lambda: b"this is not a pdf at all", {}, "unreadable"),
        (png_bytes, {}, "unreadable"),  # MuPDF would open a PNG as a one-page document
        (lambda: ZERO_PAGES, {}, "no_pages"),
        (two_pages, {"pages": []}, "no_pages"),
        (two_pages, {"pages": [2]}, "page_out_of_range"),
        (two_pages, {"pages": [-1]}, "page_out_of_range"),
        (two_pages, {"max_pages": 1}, "too_many_pages"),
        (two_pages, {"pages": [0, 1], "max_pages": 1}, "too_many_pages"),
    ],
)
def test_errors_have_category_codes(make, kwargs, code):
    with pytest.raises(LayoutError) as exc:
        analyze(make(), **kwargs)
    assert exc.value.code == code
    assert isinstance(exc.value, ValueError)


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


# ---------------------------------------------------------------- font codes


def font_page(font: str, rows: list[str], differences: str = "") -> bytes:
    """A one-page PDF whose rows are set in a font named `font` that has no font program
    and no ToUnicode map, so the text layer gives the codes as they are. `rows` are PDF
    string literals; `differences` names glyphs for codes (`1 /uniF0A7`) as Word does."""
    stream = "BT /F1 11 Tf 15 TL 72 700 Td\n" + "".join(f"({row}) Tj T*\n" for row in rows) + "ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        " /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} /Encoding << /BaseEncoding"
        f" /WinAnsiEncoding /Differences [{differences}] >> >>",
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


@pytest.mark.parametrize(
    ("font", "rows", "differences", "expected"),
    [
        # Word's Wingdings bullets, as the private-use code or as the Latin-1 letter
        ("Wingdings", ["\\001 first point", "\\001 second point"], "1 /uniF0A7", ["▪"]),
        ("Wingdings-Regular", ["\\374 first point", "\\374 second point"], "", ["✓"]),
        ("Wingdings", ["\\001 first point", "\\001 second point"], "1 /uniF0D8", ["➢"]),
        ("Wingdings", ["\\001 first point", "\\001 second point"], "1 /uniF076", ["❖"]),
        # the same private-use code in Symbol is a club, not a bullet
        ("SymbolMT", ["\\001 first point", "\\001 second point"], "1 /uniF0A7", []),
        # unreadable glyphs of an icon font that start several lines are bullets
        ("IconsRegular", ["\\001 first point", "\\001 second point"], "1 /uniE001", ["•"]),
    ],
)
def test_bullets_of_symbol_fonts_are_list_items_by_font_name(font, rows, differences, expected):
    elements = analyze(font_page(font, rows, differences)).elements
    assert [e.list_marker for e in elements if e.kind == Kind.LIST_ITEM] == expected * 2
    assert not any("" in (e.text or "") or "" in (e.text or "") for e in elements)


@pytest.mark.parametrize(
    ("font", "row", "differences", "word"),
    [
        ("SymbolMT", "The ligand (h5-C5H5) binds iron.", "", "η5"),
        ("Symbol", "The angle \\001 is small.", "1 /uniF071", "θ"),
        ("MT-Extra", "The length \\001 is small.", "1 /uniF06C", "\u2113"),
        ("AdvP4C4E74", "The sum a\\376b\\274c is small.", "", "a+b=c"),
        ("Wingdings", "The step \\001 follows it.", "1 /uniF0E0", "→"),  # maths, so an equation
        ("CMR10", "The e\\013ects are small.", "11 /uni000B", "effects"),
        # MathTime Pro 2 draws its parentheses at the codes of "." and "/"
        ("MT2MIT", "The value p.n/ is small.", "", "p(n)"),
    ],
)
def test_codes_are_read_as_what_their_font_draws(font, row, differences, word):
    rows = ["Plain text on the first line.", row, "Plain text on the last line."]
    text = " ".join(e.text or "" for e in analyze(font_page(font, rows, differences)).elements)
    assert word in text


def test_tex_extension_font_glyphs_are_read_by_the_names_the_font_gives_them():
    # calculus_notes.pdf (TeX, CMEX10): a display sum, an integral and the built-up brace of a
    # cases. The font has no table to Unicode, so the text layer gives U+FFFD for the signs and
    # private-use codes for the brace's pieces; the file names every glyph.
    data = Path(__file__).parent.joinpath("fixtures/layout/latex/calculus_notes.pdf").read_bytes()
    text = " ".join(e.text or "" for e in analyze(data).elements)
    assert "\u2211" in text and "\u222b" in text and "\u23a7 \u23a8" in text
    assert not [c for c in text if c == "\ufffd" or unicodedata.category(c) == "Co"]


def test_a_stroke_the_font_draws_over_an_l_reads_as_the_l_with_a_stroke():
    # 2505.03022.pdf (TeX, CMR10): an author's name is set with \l, which prints the glyph
    # `suppress` over a plain l. The stroke has no character of its own, so the name came out
    # with a gap mark in front of the l.
    data = Path(__file__).parent.parent.joinpath("data/real-tables/2505.03022.pdf").read_bytes()
    text = " ".join(e.text or "" for e in analyze(data, pages=[0]).elements)
    assert "D\u0142otko" in text
    assert GAP not in text

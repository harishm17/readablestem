"""Code blocks, glossary entries and footnote links (T2-16): layout, then the HTML.

Code is `<pre><code>` with its lines and indentation; a glossary is a `<dl>`; a footnote's
mark in the text links to the footnote. Pages are drawn with PyMuPDF so each shape is exact.
"""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.core.types import ConversionOptions, Kind
from readablestem.pipeline import options as run_options
from readablestem.pipeline import text_pass
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.heading_step import heading_fixes
from readablestem.pipeline.layout import analyze

BODY = 11.0
CODE = 10.0
ADVANCE = pymupdf.get_text_length("x", fontname="cour", fontsize=CODE)


def page_of(fill) -> bytes:
    doc = pymupdf.open()
    fill(doc.new_page(width=612, height=792))
    return doc.tobytes()


def html_of(pdf: bytes) -> str:
    layout = analyze(pdf)
    return render_html(
        title="T",
        lang="en",
        elements=layout.elements,
        fixes=heading_fixes(layout.elements),
        crops={},
    )


def prose(page, y: float, text: str = "The loop below adds the numbers from one to ten.") -> float:
    page.insert_text((72, y), text, fontsize=BODY, fontname="helv")
    return y + 22


def code(page, y: float, lines: list[tuple[int, str]], x: float = 72.0) -> float:
    """Courier lines, each indented by this many columns, 13 pt apart; "" is a blank line."""
    for indent, text in lines:
        if text:
            page.insert_text((x + indent * ADVANCE, y), text, fontsize=CODE, fontname="cour")
        y += 13
    return y + 10


LOOP = [(0, "for i in range(1, 11):"), (4, "total += i"), (8, "print(total)"), (0, "done = True")]


# ----------------------------------------------------------------------------- code


def test_a_run_of_monospaced_lines_is_one_code_block_with_its_indentation():
    def fill(page):
        y = prose(page, 100)
        y = code(page, y, LOOP)
        prose(page, y, "Run it and check that it prints 55.")

    elements = analyze(page_of(fill)).elements
    blocks = [e for e in elements if e.preformatted]
    assert [e.text for e in blocks] == [
        "for i in range(1, 11):\n    total += i\n        print(total)\ndone = True"
    ]
    assert [e.kind for e in elements] == [Kind.PARAGRAPH] * 3  # prose, code, prose


def test_code_is_written_as_pre_code_and_escaped():
    def fill(page):
        y = prose(page, 100)
        code(page, y, [(0, "if a < b and c > d:"), (4, 'print("ok & done")')])

    html = html_of(page_of(fill))
    assert (
        '<pre id="p1-e1"><code>if a &lt; b and c &gt; d:\n'
        "    print(&quot;ok &amp; done&quot;)</code></pre>"
    ) in html
    assert "pre { " in html  # the CSS is added because the document has code


# ------------------------------------------------------------------- kept line ends


def column(page, y: float, text: str, width: float = 468.0) -> float:
    """A justified-width paragraph wrapped by PyMuPDF, 14 pt a line."""
    rect = pymupdf.Rect(72, y, 72 + width, y + 200)
    page.insert_textbox(rect, text, fontsize=BODY, fontname="helv", lineheight=14 / BODY)
    return y + 14 * 4 + 12


def lines_at(page, y: float, lines: list[str], x: float = 72.0) -> float:
    for text in lines:
        page.insert_text((x, y), text, fontsize=BODY, fontname="helv")
        y += 14
    return y + 8


LONG = (
    "The poem works because it never says what the woods mean, and the reader supplies the "
    "meaning. It lets each reader supply a different one, and the essay goes on to compare "
    "that choice with two other poems from the same book before it turns to the last stanza."
)
VERSE = [
    "Whose woods these are I think I know.",
    "His house is in the village though;",
    "He will not see me stopping here",
    "To watch his woods fill up with snow.",
]


WRAPPED = ["Round the answer to three", "decimal places and say what", "the year depends on."]


def breaks(element) -> list[int]:
    return [r.start for r in element.runs if r.kind == "break"]


def test_short_lines_keep_their_line_ends_and_a_paragraph_that_ends_short_does_not():
    def fill(page):
        y = column(page, 100, LONG)
        y = lines_at(page, y + 6, VERSE)
        lines_at(page, y + 20, WRAPPED)  # a narrow paragraph, wrapped in mid-sentence

    elements = analyze(page_of(fill)).elements
    paragraph, verse, narrow = [e for e in elements if e.kind is Kind.PARAGRAPH]
    assert breaks(paragraph) == [] and breaks(narrow) == []
    assert verse.text == " ".join(VERSE)
    assert [verse.text[at] for at in breaks(verse)] == [" "] * 3
    assert breaks(verse) == [len(VERSE[0]), len(" ".join(VERSE[:2])), len(" ".join(VERSE[:3]))]
    assert html_of(page_of(fill)).count("<br>") == 3


# ---------------------------------------------------------------- abstract and keywords


def test_abstract_alone_on_its_line_is_a_heading_and_keywords_start_their_own_block():
    def fill(page):
        page.insert_text((72, 80), "A Study of Fog", fontsize=20, fontname="hebo")
        page.insert_text((72, 130), "Abstract", fontsize=BODY, fontname="hebo")
        y = column(page, 150, LONG)
        # one more line of the abstract, then the keywords at the same indent, no gap
        page.insert_text((72, y - 12 - 14 + 14), "Keywords: fog, verse, reading", fontsize=BODY,
                         fontname="helv")  # fmt: skip

    elements = analyze(page_of(fill)).elements
    kinds = [(e.kind, e.text) for e in elements]
    assert (Kind.HEADING, "Abstract") in kinds
    texts = [e.text for e in elements if e.kind is Kind.PARAGRAPH]
    assert texts[-1] == "Keywords: fog, verse, reading"
    assert texts[0].startswith("The poem works")
    assert "Keywords" not in texts[0]


# ------------------------------------------------------------------------ algorithms

RUNNING = (
    "It reads the verse once from left to right and keeps a single running count of the stressed|"
    "syllables for every word it meets, adding one to the count whenever the word carries a|"
    "stress, and moves on when it does not. The count is printed at the end of the verse."
)


def running(page, y: float, text: str, pitch: float = 13.5, indent: float = 0.0) -> float:
    """The lines of one paragraph ("|" ends a line), set one under the other, the first one
    `indent` further right."""
    for n, line in enumerate(text.split("|")):
        x = 72 + (indent if n == 0 else 0.0)
        page.insert_text((x, y), line, fontsize=BODY, fontname="helv")
        y += pitch
    return y + 8


ALGORITHM = [
    (0, "input: a line of verse"),
    (0, "count = 0"),
    (0, "for each word w in the line do"),
    (1, "if w is stressed then"),
    (2, "count = count + 1"),
    (1, "end if"),
    (0, "end for"),
    (0, "return count"),
]


def algorithm(page, y: float, steps=ALGORITHM, caption="Algorithm 1 Count stressed syllables"):
    if caption:
        page.insert_text((72, y), caption, fontsize=BODY, fontname="helv")
        y += 14
    for level, text in steps:
        page.insert_text((72 + 11 * level, y), text, fontsize=BODY, fontname="helv")
        y += 14
    return y + 10


# A loop line that runs to the right edge: what the loop holds starts in lower case below it.
LONG_LOOP = [
    (0, "count = 0"),
    (0, "for each word w in the line of the verse that the reader has marked for the scan do"),
    (1, "count = count + stress(w)"),
    (1, "mark w as read"),
    (0, "end for"),
    (0, "return count"),
]


# Steps in plain words, on a page of nothing else: its right edge is where the longer ones end.
HANDOUT = [
    (0, "for each cup on the tray do"),
    (1, "put a tea bag in the cup and pour the water"),
    (1, "wait three minutes"),
    (1, "take the bag out"),
    (0, "end for"),
    (0, "return the tray"),
]


# A first step in plain words that runs to the right edge, before the first loop.
LONG_FIRST = [
    (0, "Initialize the table of counts with a zero for every word that the verse can hold in it"),
    (0, "for each word w in the line do"),
    (1, "count = count + stress(w)"),
    (0, "end for"),
    (0, "return count"),
]


def fraction(page, y: float) -> float:
    """A display equation with a fraction bar: v = d / t."""
    page.insert_text((280, y + 14), "v =", fontsize=12)
    page.insert_text((306, y + 6), "d", fontsize=12)
    page.draw_line((302, y + 10), (316, y + 10), width=0.6)
    page.insert_text((306, y + 23), "t", fontsize=12)
    return y + 40


# Blocks shown by their indentation alone: no line closes them.
NO_END = [
    (0, "count = 0"),
    (0, "for each word w in the line do"),
    (1, "if w is stressed then"),
    (2, "count = count + 1"),
    (0, "return count"),
]

# The same with no "do" or "then" either, and a long second step in plain words.
LONG_SECOND = [
    (0, "Set the count to zero."),
    LONG_FIRST[0],
    (0, "for each word w in the line"),
    (1, "if w is stressed"),
    (2, "count = count + 1"),
    (0, "output the count of the line"),
]


def test_an_algorithm_keeps_its_lines_and_three_indent_levels():
    for listed in (ALGORITHM, LONG_LOOP, HANDOUT, LONG_FIRST, NO_END, LONG_SECOND):

        def fill(page, listed=listed):
            y = 100.0 if listed is HANDOUT else running(page, 100, RUNNING)
            y = algorithm(page, y + 10, listed)
            # A display equation of the text, and the sentence going on after it (on two pages
            # set in from the left, as the first line of a paragraph is).
            y = fraction(page, y)
            where = "where d = 12 is the length of the verse and t = 3 its count."
            set_in = listed is ALGORITHM or listed is NO_END
            running(page, y + 10, where, indent=15.0 if set_in else 0.0)

        elements = analyze(page_of(fill)).elements
        steps = [e for e in elements if e.preformatted]
        assert len(steps) == 1
        assert steps[0].text.split("\n") == ["  " * level + text for level, text in listed]
        captions = [e.text for e in elements if (e.text or "").startswith("Algorithm 1")]
        assert captions == ["Algorithm 1 Count stressed syllables"]  # its own block, above
        assert any(  # a paragraph still, its two values inline equations
            (e.text or "").startswith("where ") and not e.preformatted for e in elements
        )

    # A bold letter in a step that waits for evidence (notation memory) is put back as a plain
    # letter: the lines stay as they were, one to a step, and keep their indentation.
    def bold_letter(page):
        y = algorithm(page, 100)
        end = 72 + pymupdf.get_text_length(ALGORITHM[0][1], fontname="helv", fontsize=BODY)
        page.insert_text((end + 4, 100 + 14), "W", fontsize=BODY, fontname="hebo")
        return y

    with run_options.using(ConversionOptions(notation_memory=True)):
        (step,) = [e for e in analyze(page_of(bold_letter)).elements if e.preformatted]
    assert step.text.split("\n")[3:5] == ["  if w is stressed then", "    count = count + 1"]
    assert step.text.split("\n")[0] == "input: a line of verse W"

    # The index of a tall expression hangs a little under the end of its step (the text layer
    # sets it apart): it is part of that step, and the steps after it stay in the block.
    def hanging(page):
        page.insert_text((72, 100), "Algorithm 3 Estimate a value", fontsize=BODY, fontname="helv")
        y = 114.0
        for text in ("1: Set the start value.", "2: for k = 0 to M do", "3: Set a = b + c."):
            page.insert_text((72, y), text, fontsize=BODY, fontname="helv")
            y += 14
        small = "4: y = SGDstep(x, z"  # a step set smaller than the others, an index under its end
        page.insert_text((72, y - 4), small, fontsize=8, fontname="helv")
        end = 72 + pymupdf.get_text_length(small, fontname="helv", fontsize=8)
        page.insert_text((end - 8, y + 3.5), "1:T).", fontsize=8, fontname="symb")
        for text in ("5: Stop if the criteria are met.", "6: end for"):
            page.insert_text((72, y + 18), text, fontsize=BODY, fontname="helv")
            y += 14

    (step,) = [e for e in analyze(page_of(hanging)).elements if e.preformatted]
    assert [line[:2] for line in step.text.split("\n")] == ["1:", "2:", "3:", "4:", "5:", "6:"]

    # The nearest thing the indent proof must not take: two paragraphs under a caption, each set
    # in on its first line, with lines that open "For" and "If" (set in, then back out).
    def paragraphs(page):
        page.insert_text((72, 100), "Algorithm 2 Overview of the method", fontsize=BODY)
        text = [
            (87, "We take every verse of the poem and scan it one word at a time until the"),
            (72, "end is reached. For every word of the verse we count the stressed syllables"),
            (72, "and add them to the running total, which is kept for the whole poem."),
            (87, "If the total is above the threshold then the verse is marked as heavy and"),
            (72, "we go on to the next one. For each marked verse we write a line in the margin"),
            (72, "and return to the start of the poem when all verses have been read."),
        ]
        for n, (x, line) in enumerate(text):
            page.insert_text((x, 128 + 13.5 * n), line, fontsize=BODY)

    assert not [e for e in analyze(page_of(paragraphs)).elements if e.preformatted]

    # With no caption, an algorithm whose first lines say what it takes and gives, and whose
    # steps are set in one level only (two indents), is still found.
    two_levels = [
        (0, "Input: a line of verse"),
        (0, "Output: the count of stressed words"),
        (0, "count = 0"),
        (0, "for each word w in the line do"),
        (1, "if w is stressed then count = count + 1"),
        (0, "end for"),
        (0, "return count"),
    ]

    def bare(page):
        y = running(page, 100, RUNNING)
        algorithm(page, y + 10, two_levels, caption=None)

    (step,) = [e for e in analyze(page_of(bare)).elements if e.preformatted]
    assert step.text.split("\n") == ["  " * level + text for level, text in two_levels]


NUMBERED = [
    (0, "count = 0"),
    (0, "for each word w in the line do"),
    (1, "if w is stressed then"),
    (2, "count = count + 1"),
    (1, "end if"),
    (0, "end for"),
    (0, "return count"),
]


def numbered_algorithm(
    page,
    y: float,
    steps=NUMBERED,
    caption="Algorithm 2 Scan a verse",
    wrapped=None,
    stop=":",
    preamble=None,
    apart=None,
):
    """Steps numbered "1:", "2:" in a left gutter, indented by level; a step listed in `wrapped`
    goes on at the left edge of the text on a second line. `preamble`: a line under the caption,
    in the gutter (an "Input:" line). `apart`: the number of a step whose words are set far from
    its number (the text layer then lists the number in a row of its own)."""
    if caption:
        page.insert_text((72, y), caption, fontsize=BODY, fontname="helv")
        y += 14
    if preamble:
        page.insert_text((72, y), preamble, fontsize=BODY, fontname="helv")
        y += 14
    for n, (level, text) in enumerate(steps, 1):
        page.insert_text((72, y), f"{n}{stop}", fontsize=BODY - 1, fontname="helv")
        x = 300 if n == apart else 95 + 11 * level
        page.insert_text((x, y), text, fontsize=BODY, fontname="helv")
        y += 14
        if wrapped and n in wrapped:
            page.insert_text((95, y), wrapped[n], fontsize=BODY, fontname="helv")
            y += 14
    return y + 10


NUMBERED_LINES = [
    "1: count = 0",
    "2: for each word w in the line do",
    "3:   if w is stressed then",
    "4:     count = count + 1",
    "5:   end if",
    "6: end for",
    "7: return count",
]


NUMBERED_LINES_PLAIN = [" ".join(line.split()) for line in NUMBERED_LINES]


def test_numbered_steps_keep_their_numbers_apart_and_their_indentation_with_or_without_a_caption():
    # The last one is numbered as a word processor numbers a list ("1."), under its caption.
    for caption, stop in (
        ("Algorithm 2 Scan a verse", ":"),
        (None, ":"),
        ("Algorithm 2 Scan a verse", "."),
    ):

        def fill(page, caption=caption, stop=stop):
            y = prose(page, 100, "The scan of a verse is listed in")
            y = prose(page, y, "Algorithm 2.")  # a sentence's last line, not a caption
            y = numbered_algorithm(page, y, caption=caption, stop=stop)
            prose(page, y + 10, "The count is printed after the last word.")

        elements = analyze(page_of(fill)).elements
        steps = [e for e in elements if e.preformatted]
        assert len(steps) == 1
        assert steps[0].text.split("\n") == [n.replace(":", stop, 1) for n in NUMBERED_LINES]
        assert caption is None or any(e.text == caption for e in elements)

    # An appendix's caption ("Algorithm A-1") takes the "Input:" line under it into the block,
    # and a number alone in its row (its step's words are set far to the right) keeps its step.
    for caption, extra in (
        ("Algorithm A-1 Scan a verse", {"preamble": "Input: a line of verse"}),
        ("Algorithm 2 Scan a verse", {"apart": 4}),
    ):

        def appendix(page, caption=caption, extra=extra):
            y = prose(page, 100, "The scan of a verse is listed below.")
            y = numbered_algorithm(page, y + 10, caption=caption, **extra)
            prose(page, y + 10, "The count is printed after the last word.")

        elements = analyze(page_of(appendix)).elements
        (block,) = [e for e in elements if e.preformatted]
        lines = [" ".join(line.split()) for line in block.text.split("\n")]
        assert lines == [
            *([extra["preamble"]] if "preamble" in extra else []),
            *NUMBERED_LINES_PLAIN,
        ]
        assert any(e.text == caption for e in elements)


def justified(page, y: float, text: str = " ".join([LONG] * 3)) -> float:
    """A paragraph set to both margins (72 to 540), 14 pt a line: nine lines of `LONG`."""
    rect = pymupdf.Rect(72, y, 540, y + 130)
    left = page.insert_textbox(
        rect, text, fontsize=BODY, fontname="helv", lineheight=14 / BODY, align=3
    )
    assert left >= 0
    return y + 14 * 9 + 12


def test_numbered_exercises_and_a_numbered_table_are_not_algorithms():
    def exercises(page):
        y = prose(
            page, 100, "Ask each student to do the following exercises before the next class."
        )
        for n, text in enumerate(
            [
                "Describe how a verse is scanned for stress marks.",
                "Explain why the count of stressed syllables matters.",
                "Compare the scansion of two poems by the same author.",
                "Write a short note on what you found and why it matters.",
            ],
            1,
        ):
            page.insert_text((72, y), f"{n}.", fontsize=BODY, fontname="helv")
            page.insert_text((95, y), text, fontsize=BODY, fontname="helv")
            y += 14
        prose(page, y + 10, "Hand your answers in by Friday.")

    def table(page):
        y = 100.0
        rows = [("Alpha", "low"), ("Beta", "high"), ("Gamma", "mid"), ("Delta", "low")]
        for n, (name, level) in enumerate(rows, 1):
            page.insert_text((72, y), str(n), fontsize=BODY, fontname="helv")
            page.insert_text((120, y), name, fontsize=BODY, fontname="helv")
            page.insert_text((250, y), level, fontsize=BODY, fontname="helv")
            y += 16

    def numbered(page, y, items, stop):
        for n, text in enumerate(items, 1):
            page.insert_text((72, y), f"{n}{stop}", fontsize=BODY, fontname="helv")
            page.insert_text((95, y), text, fontsize=BODY, fontname="helv")
            y += 14
        return y

    def euclid(page):  # a textbook's algorithm, written as a list of sentences
        y = prose(page, 100, "The oldest method we know is the one below.")
        y = prose(page, y, "Algorithm 5.1 (Euclid)") - 8
        items = [
            "If b is zero, stop: the greatest common divisor is a.",
            "For any other b, divide a by b.",
            "Call the remainder r.",
            "Write r under b.",
            "Check the sign of r.",
            "Replace a by b.",
            "Replace b by r.",
            "Write the new pair down.",
            "If r is not zero, go back to step 2.",  # "10." sets its words a digit further right
            "Stop: the answer is a.",
            "Return to the caller.",
        ]
        for n, text in enumerate(items, 1):  # no tab stop: the words follow the number
            page.insert_text((72, y), f"{n}. {text}", fontsize=BODY, fontname="helv")
            y += 14
        prose(page, y + 10, "The pair gets smaller at every pass.")

    def questions(page):  # numbers with no stop, and first words that are step words
        y = prose(page, 100, "Answer all questions.")
        items = [
            "If f(x) = 3x + 2, find f(4).",
            "For the function g(x) = x^2, find g(-3).",
            "If h(x) = f(g(x)), find h(1).",
            "Return to question 1.",
        ]
        numbered(page, y, items, "")

    for fill in (exercises, table, euclid, questions):
        assert not [e for e in analyze(page_of(fill)).elements if e.preformatted]


# ------------------------------------------------------------------------- glossary


def terms_page(fill_entries):
    def fill(page):
        page.insert_text((72, 80), "Key Terms", fontsize=18, fontname="hebo")
        fill_entries(page)

    return page_of(fill)


def test_a_term_at_the_margin_over_its_indented_definition_is_a_definition_list():
    def entries(page):
        y = 120.0
        for term, lines in [
            ("alpha decay", ["loss of an alpha particle", "during radioactive decay"]),
            ("half-life", ["time for half of the atoms", "in a sample to decay"]),
        ]:
            page.insert_text((72, y), term, fontsize=BODY, fontname="tiro")
            for k, line in enumerate(lines):
                page.insert_text((102, y + 15 * (k + 1)), line, fontsize=BODY, fontname="tiro")
            y += 15 * (len(lines) + 1) + 14

    elements = analyze(terms_page(entries)).elements
    found = [(e.text[: e.term_end], e.text[e.term_end :].strip()) for e in elements if e.term_end]
    assert found == [
        ("alpha decay", "loss of an alpha particle during radioactive decay"),
        ("half-life", "time for half of the atoms in a sample to decay"),
    ]
    html = html_of(terms_page(entries))
    assert (
        '<dl><dt id="p1-e1"><strong>alpha decay</strong></dt>'
        "<dd>loss of an alpha particle during radioactive decay</dd>"
        '<dt id="p1-e2"><strong>half-life</strong></dt>'
        "<dd>time for half of the atoms in a sample to decay</dd></dl>"
    ) in html


def test_capital_letters_alone_on_their_lines_head_the_sections_of_an_index():
    def fill(page):
        page.insert_text((72, 80), "Index", fontsize=18, fontname="hebo")
        y = 120.0
        for letter, words in [
            ("A", ["acceleration, 4", "angle, 9"]),
            ("B", ["body, 12", "buoyancy, 15"]),
            ("C", ["circuit, 20", "current, 22"]),
        ]:
            page.insert_text((72, y), letter, fontsize=BODY, fontname="hebo")
            y += 18
            for word in words:
                page.insert_text((72, y), word, fontsize=BODY, fontname="helv")
                y += 14
            y += 10

    fixes = heading_fixes(analyze(page_of(fill)).elements)
    headings = [(f.heading.text, f.heading.level) for f in fixes if f.heading]
    assert headings == [("Index", 1), ("A", 2), ("B", 2), ("C", 2)]


# ------------------------------------------------------------------------ footnotes


def footnote_pdf() -> bytes:
    def fill(page):
        lead = "Water boils at one hundred degrees"
        page.insert_text(
            (72, 100),
            "The boiling point of water depends on the pressure above it.",
            fontsize=BODY,
            fontname="helv",
        )
        page.insert_text((72, 115), lead, fontsize=BODY, fontname="helv")
        width = pymupdf.get_text_length(lead, fontname="helv", fontsize=BODY)
        page.insert_text((72 + width + 0.5, 110), "1", fontsize=7, fontname="helv")
        page.insert_text((72 + width + 5, 115), " at sea level.", fontsize=BODY, fontname="helv")
        page.draw_line((72, 720), (200, 720))
        page.insert_text((72, 735), "1 Pressure matters.", fontsize=8)

    return page_of(fill)


def test_a_footnote_mark_links_to_its_footnote():
    layout = analyze(footnote_pdf())
    body, note = layout.elements
    assert note.text.startswith("1 Pressure")
    (link,) = body.links
    assert (link.kind, link.target_id) == ("internal", note.id)
    assert (body.text or "")[link.start : link.end] == "1"
    html = html_of(footnote_pdf())
    # the mark is raised text too (T2-4): the link wraps the <sup>
    assert f'<a href="#{note.id}"><sup>1</sup></a>' in html
    assert f'<p id="{note.id}">1 Pressure matters.</p>' in html


def named_footnote_pdf() -> bytes:
    """A page whose file names its footnote the way hyperref does (a destination `Hfootnote.2`
    above the note's line, a link to it from the mark), with a numbered line in small type low
    on the page that no destination points at, and a mark touching the word after it."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 85), "A sentence long enough to make a paragraph.", fontsize=BODY)
    page.insert_text(
        (72, 100), "The pressure matters a great deal here.", fontsize=BODY, fontname="helv"
    )
    width = pymupdf.get_text_length(
        "The pressure matters a great deal here.", fontname="helv", fontsize=BODY
    )
    page.insert_text((72 + width, 95), "2", fontsize=7, fontname="helv")
    page.insert_text((72 + width + 4.5, 100), "Next we measure it.", fontsize=BODY, fontname="helv")
    # a line of terms becomes list items made from its text, with no rows of their own
    page.insert_text((72, 160), "Section Key Terms", fontsize=16, fontname="hebo")
    x = 72.0
    for term in ("absolute pressure", "gauge pressure", "pascal"):
        page.insert_text((x, 190), term, fontsize=BODY)
        x += pymupdf.get_text_length(term, fontname="helv", fontsize=BODY) + 13.0
    page.draw_line((72, 700), (200, 700))
    page.insert_text((72, 715), "1 A line number in small type.", fontsize=8)
    page.insert_text((72, 735), "2 Pressure is measured in pascals.", fontsize=8)
    names = doc.get_new_xref()
    doc.update_object(names, f"<< /Names [(Hfootnote.2) [{page.xref} 0 R /XYZ 72 66 null]] >>")
    tree = doc.get_new_xref()
    doc.update_object(tree, f"<< /Dests {names} 0 R >>")
    doc.xref_set_key(doc.pdf_catalog(), "Names", f"{tree} 0 R")
    annot = doc.get_new_xref()
    x0, x1 = 72 + width, 72 + width + 4.5
    doc.update_object(
        annot,
        f"<< /Type /Annot /Subtype /Link /Rect [{x0} {792 - 102} {x1} {792 - 88}] "
        "/Border [0 0 0] /A << /S /GoTo /D (Hfootnote.2) >> >>",
    )
    doc.xref_set_key(page.xref, "Annots", f"[{annot} 0 R]")
    return doc.tobytes()


def test_a_file_that_names_its_footnotes_decides_which_blocks_are_footnotes():
    layout = analyze(named_footnote_pdf())
    by_id = {e.id: e for e in layout.elements}
    notes = [by_id[n.element_id] for n in layout.notices if n.code == "footnote"]
    # the destination's line is the footnote; the numbered small line next to it is not one
    assert [n.text for n in notes] == ["2 Pressure is measured in pascals."]
    body = layout.elements[0]
    (link,) = body.links
    assert (link.kind, link.target_id) == ("internal", notes[0].id)
    # the raised mark is set off from the word it touches, not read as part of it
    assert "here.2 Next we" in (body.text or "")
    # a list made from a line of terms is read too (it stopped the whole document once)
    terms = [e.text for e in layout.elements if e.kind == Kind.LIST_ITEM]
    assert terms == ["absolute pressure", "gauge pressure", "pascal"]


# ------------------------------------------------------------------------- contents


def contents_pdf() -> bytes:
    def fill(page):
        page.insert_text((72, 80), "Contents", fontsize=18, fontname="hebo")
        y = 120.0
        for indent, title, number in [
            (0, "1 Motion", "3"),
            (16, "1.1 Speed", "4"),
            (16, "1.2 Velocity", "9"),
            (0, "2 Forces", "15"),
        ]:
            dots = " ." * 40
            page.insert_text((72 + indent, y), title + dots, fontsize=BODY, fontname="helv")
            page.insert_text((520, y), number, fontsize=BODY, fontname="helv")
            y += 18
        page.insert_text((72, 300), "1 Motion", fontsize=16, fontname="hebo")
        page.insert_text((72, 330), "1.1 Speed", fontsize=13, fontname="hebo")

    return page_of(fill)


def test_a_contents_page_with_dot_leaders_is_nested_links_to_the_headings_without_leaders():
    pdf = contents_pdf()
    elements = analyze(pdf).elements
    entries = [e for e in elements if e.kind == Kind.LIST_ITEM]
    # Each entry keeps its printed page number, after its title and a space, as a run of its own.
    assert [(e.text, e.list_level) for e in entries] == [
        ("1 Motion 3", 1),
        ("1.1 Speed 4", 2),
        ("1.2 Velocity 9", 2),
        ("2 Forces 15", 1),
    ]
    assert [[e.text[r.start : r.end] for r in e.runs if r.kind == "page"] for e in entries] == [
        ["3"],
        ["4"],
        ["9"],
        ["15"],
    ]
    assert not [e for e in elements if e.kind == Kind.PARAGRAPH]  # no stray page numbers
    # Two entries share a title with a heading ("1 Motion", "1.1 Speed"); "1.2" and "2" name none.
    by_text = {e.text: e for e in entries}
    heads = [e for e in elements if e.kind == Kind.HEADING and e.text != "Contents"]
    assert [h.text for h in heads] == ["1 Motion", "1.1 Speed"]
    assert [(k.kind, k.target_id) for k in by_text["1 Motion 3"].links] == [
        ("internal", heads[0].id)
    ]
    assert by_text["1.2 Velocity 9"].links == [] and by_text["2 Forces 15"].links == []
    html = html_of(pdf)
    assert f'<a href="#{heads[0].id}">1 Motion <span class="page-number">3</span></a>' in html
    assert ". . ." not in html
    # The glyph account: only the 4 x 40 leader dots are left out; the numbers are in the output.
    assert len(analyze(pdf).glyphs[0].lost["contents"]) == 4 * 40


def numbers_only_contents(page_index: int = 0, heading: bool = True) -> bytes:
    """A contents list with no leaders: each title at the margin and its page number apart,
    at the right edge, and a real section heading right under the list."""

    def fill(page):
        if heading:
            page.insert_text((72, 80), "Contents", fontsize=18, fontname="hebo")
        y = 120.0
        for title, number in [
            ("Motion", "3"),
            ("Forces", "9"),
            ("Energy", "15"),
            ("Waves", "21"),
            ("Light", "30"),
            ("Heat", "41"),
            ("Fields", "52"),
            ("Atoms", "63"),
        ]:
            page.insert_text((72, y), title, fontsize=BODY, fontname="helv")
            width = pymupdf.get_text_length(number, fontname="helv", fontsize=BODY)
            page.insert_text((540 - width, y), number, fontsize=BODY, fontname="helv")
            y += 18
        page.insert_text((72, y + 14), "Motion", fontsize=16, fontname="hebo")
        page.insert_text((72, y + 40), "A body stays at rest.", fontsize=BODY, fontname="helv")

    doc = pymupdf.open()
    for _ in range(page_index):
        doc.new_page(width=612, height=792)
    fill(doc.new_page(width=612, height=792))
    return doc.tobytes()


def test_a_contents_list_with_no_leaders_keeps_its_numbers_and_is_not_a_table():
    elements = analyze(numbers_only_contents()).elements
    assert [e.kind for e in elements] == [Kind.HEADING] + [Kind.LIST_ITEM] * 8 + [
        Kind.HEADING,
        Kind.PARAGRAPH,
    ]
    entries = elements[1:9]
    assert [e.text for e in entries[:3]] == ["Motion 3", "Forces 9", "Energy 15"]
    # "Motion" under the list is the real section heading; the first entry links to it.
    assert [(k.kind, k.target_id) for k in entries[0].links] == [("internal", elements[9].id)]


def quiz_pdf() -> bytes:
    """Two questions with options "(a)" to "(c)"; the marker of the right answer is in bold."""

    def fill(page):
        y = 100.0
        for question, right in (("1.", 1), ("2.", 2)):
            page.insert_text((72, y), f"{question} Which statement is correct?", fontsize=BODY)
            for i, option in enumerate(("The speed is constant", "The force is zero", "None")):
                y += 16
                page.insert_text(
                    (90, y),
                    f"({'abc'[i]})",
                    fontsize=BODY,
                    fontname="hebo" if i == right else "helv",
                )
                page.insert_text((115, y), option, fontsize=BODY, fontname="helv")
            y += 30

    return page_of(fill)


def test_a_printed_list_marker_set_in_bold_is_written_in_bold():
    pdf = quiz_pdf()
    elements = text_pass.apply(pdf, analyze(pdf).elements, pages=[0]).elements
    html = render_html(title="T", lang="en", elements=elements, fixes={}, crops={})
    bold = '<span class="list-marker"><strong>({})</strong></span>'
    assert bold.format("b") in html and bold.format("c") in html
    assert html.count("<strong>") == 2 and html.count('class="list-marker"') == 6


# ------------------------------------------------------------------------- axe


@pytest.mark.browser
def test_code_definitions_and_contents_pass_axe_in_chromium():
    from readablestem.pipeline.html_checks import axe_checks

    def fill(page):
        page.insert_text((72, 80), "Contents", fontsize=18, fontname="hebo")
        for i, title in enumerate(["1 Motion", "2 Forces"]):
            page.insert_text((72, 110 + 18 * i), title + " ." * 30, fontsize=BODY, fontname="helv")
            page.insert_text((520, 110 + 18 * i), str(3 + 4 * i), fontsize=BODY, fontname="helv")
        y = prose(page, 200)
        code(page, y, [(0, "result = compute_the_total(first_value, second_value, third_value)")])
        page.insert_text((72, 300), "Key Terms", fontsize=18, fontname="hebo")
        page.insert_text((72, 330), "Loop", fontsize=BODY, fontname="hebo")
        page.insert_text((72, 345), "A piece of code that repeats.", fontsize=BODY, fontname="helv")

    checks = axe_checks(html_of(page_of(fill)))
    if checks == [] or (len(checks) == 1 and checks[0].code == "skipped"):
        pytest.skip("axe-core needs Playwright and its Chromium")
    assert [c.name for c in checks] == ["axe"] and checks[0].passed

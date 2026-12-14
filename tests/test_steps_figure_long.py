"""Long descriptions, chart data tables and the colour-only flag (FEATURE_LONG_DESCRIPTIONS)
in the figure step, with FakeVisionClient: the option off sends exactly what it did
before; on, the long prompt, the figure's labels as fenced context, and the review tiers
of the content features (unsure description: a note; values read from the
image: a required decision; colour only: no change)."""

from __future__ import annotations

import re
import time
from decimal import Decimal

import pymupdf
import pytest

from readablestem.config import MAIN_MODEL
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import ConversionOptions, Element, Fix, Kind, Status, grid_problems
from readablestem.models.fake import FakeVisionClient
from readablestem.models.pricing import output_token_limit
from readablestem.models.prompts import load_prompt
from readablestem.pipeline import figure_details, options
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.figure_step import (
    LONG_MAX_OUTPUT_TOKENS,
    LONG_PROMPT_VERSION,
    LONG_RETRY_MAX_OUTPUT_TOKENS,
    MAX_OUTPUT_TOKENS,
    PROMPT_VERSION,
    describe,
    long_description_missing,
)
from readablestem.pipeline.notices import from_fixes
from test_steps_support import make_settings, use_fallback_router

PNG = b"\x89PNG figure crop"
SETTINGS = make_settings()
ALT = "Line graph of position versus time: position rises steadily, then levels off."
LONG = (
    "Line graph of the position of a car against time.\n"
    "The horizontal axis is time in seconds, from 0 to 8. The vertical axis is position "
    "in metres, from 0 to 2400.\n"
    "Position rises in a straight line from 400 m at 0 s to 2000 m at 6.40 s."
)
HEADER = ["Time (s)", "Position (m)"]
ROWS = [["0", "400"], ["0.50", "525"], ["6.40", "2000"]]
MINUS, EN, THIN, SUP3, ZWSP = chr(0x2212), chr(0x2013), chr(0x2009), chr(0xB3), chr(0x200B)
# The labels layout found in the figure region (Element.text of a figure).
LABELS = "Position, d (m) 2400 2000 1600 1200 800 525 0 1 2 3 4 5 6 7 8 0.50 6.40 d0 = 400"


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


@pytest.fixture
def long_on():
    with options.using(ConversionOptions(long_descriptions=True)):
        yield


def element(text: str | None = LABELS, caption: str | None = "Figure 2.3 A car.") -> Element:
    return Element(
        id="p1-e5",
        kind=Kind.FIGURE,
        page=0,
        bbox=(72.0, 200.0, 400.0, 420.0),
        order=5,
        text=text,
        caption=caption,
    )


def short(**kw) -> dict:
    return {"figure_type": "chart", "decorative": False, "alt": ALT, "confidence": 0.93, **kw}


def picture_of_table(rows: list[list[str]], header_rows: int = 1) -> dict:
    """A `table_image`'s table as the model gives it: compact rows of cell strings."""
    return {"header_rows": header_rows, "rows": rows}


def long(*, table=True, picture=None, **kw) -> dict:
    answer = {
        **short(),
        "long_description": LONG,
        "long_description_unsure": False,
        "data_table": {"header": HEADER, "rows": ROWS} if table else None,
        "table": picture,
        "values_printed": True,
        "colour_only": False,
    }
    answer.update(kw)
    return answer


def run(answer: dict, el: Element | None = None) -> tuple[Fix, FakeVisionClient]:
    client = FakeVisionClient(defaults={"figure": answer})
    fix = describe(el or element(), PNG, client=client, settings=SETTINGS, context_text="Near.")
    return fix, client


def codes(fix: Fix) -> set[str | None]:
    return {c.code for c in fix.failed_checks}


# ---------------------------------------------------------------------- option on


def test_on_sends_the_long_prompt_with_the_labels_fenced(long_on):
    _, client = run(long())
    (request,) = client.requests
    assert request.prompt_version == LONG_PROMPT_VERSION != PROMPT_VERSION
    assert request.instructions == load_prompt("figure_long").text
    assert request.max_output_tokens == LONG_MAX_OUTPUT_TOKENS
    assert request.model == MAIN_MODEL
    assert request.context_text is not None
    assert request.context_text.endswith(f"Labels in the figure: {LABELS}")
    assert LABELS not in request.instructions  # document text only travels as data


def test_a_long_description_is_stored_cleaned_and_needs_nothing(long_on):
    messy = f"  Line graph of the position of a car{ZWSP} against time.  \n\n" + LONG
    fix, _ = run(long(long_description=messy, data_table=None))
    assert fix.status is Status.ACCEPTED and fix.review == "none"
    assert fix.figure is not None and fix.figure.long_description is not None
    lines = fix.figure.long_description.split("\n")
    assert lines[0] == "Line graph of the position of a car against time."
    assert "" not in lines
    assert all(c.passed for c in fix.checks)
    assert "figure.long_description" in {c.name for c in fix.checks}


@pytest.mark.parametrize(
    "text",
    [
        "Too short.",
        "See https://example.com/figure for the data behind this picture.",
        "The curve is "
        + " ".join(f"\\(x_{{{n}}}\\)" for n in range(201)),  # more formulas than a page draws
    ],
)
def test_an_unusable_long_description_is_dropped_without_a_decision(long_on, text):
    fix, _ = run(long(long_description=text, data_table=None))
    assert fix.figure is not None and fix.figure.long_description is None
    assert fix.status is Status.ACCEPTED and fix.review == "none"
    assert long_description_missing(fix)  # the job page's notice, not a decision


TRANSCRIPT = (
    "Problem 3. Solve \\(\\alpha x^2 = 4\\) for x.\n"
    "• see https://example.com/notes and the <b> tag\n"
    "1. Divide by \\(\\alpha\\)."
)


@pytest.mark.parametrize("long_descriptions", [True, False], ids=["long-on", "long-off"])
def test_a_picture_of_writing_is_transcribed_or_noted(long_descriptions):
    """With long descriptions on, a `text_image` gets its transcription as the long description
    (a web address, a tag and a LaTeX command are its content, not markup) and no notice; with
    them off there is no transcription, and the figure has the notice (never a decision)."""
    fields = {"figure_type": "text_image", "alt": "Handwritten working for problem 3."}
    answer = (
        long(**fields, long_description=TRANSCRIPT, data_table=None, values_printed=False)
        if long_descriptions
        else short(**fields)  # the short prompt's schema has no long-description fields
    )
    with options.using(ConversionOptions(long_descriptions=long_descriptions)):
        fix, _ = run(answer)
    assert fix.figure is not None and fix.status is Status.ACCEPTED
    assert (fix.figure.role, fix.figure.figure_type) == ("text-image", "other")
    assert (fix.figure.long_description == TRANSCRIPT) is long_descriptions
    assert fix.figure.transcribed is long_descriptions  # recorded on the figure
    found = from_fixes([element()], [fix], long_descriptions=long_descriptions)
    expected = [] if long_descriptions else ["picture_writing_not_transcribed"]
    assert [n.code for n in found] == expected


@pytest.mark.parametrize(
    "case", ["maths-fails", "table-not-shown", "all-disagree", "value-misread", "stray-numbers"]
)
def test_a_copy_of_a_picture_that_cannot_be_written_is_a_decision(long_on, case):
    """A formula in the model's transcription that cannot be written as maths would reach the
    student as raw LaTeX, and a picture's table that was given and is not shown (the region's
    text holds some of the table's own numbers but not all, or as many numbers as the table and
    none of them the table's, or a value fewer times than the table) is content nobody has: a
    person is
    asked (`picture_writing_lost`), never accepted silently, whatever else was kept, and its
    proposal is the one shape of every lost table: no data table, the rows as the model gave
    them in the long description. Numbers of the region that are not the table's ("Page 12
    Section 3") are no layer: the table is written. (The description of any other figure holds
    no LaTeX at all: it is dropped as markup.)"""
    if case == "maths-fails":
        bad = f"{LONG} The rate is \\(\\frac{{1}}{{3\\) per second."
        answer = long(figure_type="text_image", long_description=bad, data_table=None)
        region = LABELS
    else:
        # (90 misread as another value: the table has two numbers, one of them twice)
        washers = "40" if case in {"value-misread", "all-disagree"} else "90"
        counts = picture_of_table(
            [["Item", "Count"], ["bolts", "40"], ["nuts", "75"], ["washers", washers]]
        )
        answer = long(
            figure_type="text_image", long_description=TRANSCRIPT, table=False, picture=counts
        )
        region = {
            "stray-numbers": "Page 12 Section 3",
            "all-disagree": "bolts 41 nuts 76",  # as many numbers as the table's distinct ones
            "value-misread": "bolts 40 nuts 75 washers 90",
        }.get(case, "Items 40 and 75, page 12")
    fix, _ = run(answer, element(text=region))
    if case == "stray-numbers":
        assert fix.status is Status.ACCEPTED and "picture_writing_lost" not in codes(fix)
        assert fix.figure is not None and fix.figure.data_basis == "printed"
        assert "washers" in student_page(fix)
        return
    assert fix.status is Status.NEEDS_REVIEW and fix.review == "required"
    assert "picture_writing_lost" in codes(fix)
    if case != "maths-fails":
        assert fix.figure is not None and fix.figure.data_table is None
        assert f"washers; Count: {washers}" in (fix.figure.long_description or "")


@pytest.mark.parametrize("kind", ["transcription", "grid", "row-text", "lost"])
def test_a_doubted_copy_of_a_picture_goes_to_a_reviewer_not_dropped(long_on, kind):
    """The confidence covers every word of a copy, so a low one means a person checks the copy
    (the text, the table or its rows read out), whichever way it was kept; a table that could
    not be kept at all is a decision whose proposal is its rows as the model gave them."""
    answer = long(
        figure_type="text_image" if kind == "transcription" else "table_image",
        alt="Handwritten working for problem 3.",
        confidence=0.2,
        long_description=TRANSCRIPT if kind == "transcription" else TITLE,
        long_description_unsure=True,
        table=False,
        picture=None
        if kind == "transcription"
        else picture_of_table({"grid": SMALL, "row-text": GLOSSARY}.get(kind, note_cell("A \\ B"))),
        values_printed=False,
    )
    fix, _ = run(answer, element(text=None))
    assert fix.status is Status.NEEDS_REVIEW and fix.figure is not None
    if kind == "transcription":
        assert fix.figure.long_description == TRANSCRIPT and fix.figure.transcribed
    elif kind == "grid":
        assert fix.figure.data_table is not None and "red" in student_page(fix)
    elif kind == "row-text":
        assert fix.figure.transcribed and "term 60" in (fix.figure.long_description or "")
    else:
        assert fix.review == "required" and "picture_writing_lost" in codes(fix)
        assert "A \\ B" in (fix.figure.long_description or "")


def test_program_code_in_a_transcription_keeps_its_layout_in_a_code_block(long_on):
    # A block (its fence may name the language), and a one-line block written inline: the
    # words after it stay words, with their maths.
    code = '```python\n  for i in range(3):\n      print(i)\nm = re.match(r"\\(\\d\\)", s)\n```'
    answer = long(
        figure_type="text_image",
        alt="A screenshot of a loop.",
        long_description=f"The call:\n```print(1)```\nThe loop:\n{code}\nAfter it, \\(x^2\\).",
        data_table=None,
    )
    fix, _ = run(answer)
    assert fix.figure is not None and fix.figure.transcribed
    html = figure_details.render_details(
        fix.figure, "Figure 1 A loop.", table_id=None, authored_class="a"
    )
    blocks = re.findall(r"<pre[^>]*>(.*?)</pre>", html, re.S)
    assert len(blocks) == 2
    assert "print(1)" in blocks[0] and "  for i in range(3):\n      print(i)" in blocks[1]
    assert html.rindex("</pre>") < html.index("After it") < html.index("<math")
    assert figure_details.unconverted_maths(fix.figure.long_description) == 0  # code is not maths


@pytest.mark.parametrize("exam", [False, True])
@pytest.mark.parametrize(
    "roomy",
    ["cut-off", "no-answer", "no-budget"],
)
@pytest.mark.parametrize("short_type", ["text_image", "diagram", "chart"])
def test_a_long_answer_that_does_not_finish_is_asked_again_with_room_then_short(
    exam, roomy, short_type
):
    """A long answer cut off at its limit is asked once more with room; when that gives nothing
    for any reason (cut off again, a refusal, or the job's budget cannot hold it) the short
    prompt is asked, and never also the fallback model. An exam keeps its own prompt. What the
    long prompt was asked to copy out did not come back, so a person is asked, whatever the
    short prompt then calls the figure (a dense annotated page may be called a diagram)."""

    def answer(request):
        if request.max_output_tokens == MAX_OUTPUT_TOKENS:
            return short(figure_type=short_type)
        if roomy == "no-budget" and request.max_output_tokens == LONG_RETRY_MAX_OUTPUT_TOKENS:
            raise BudgetExceeded("job_usd", "the job cannot hold it")
        return {"cut": "off"}  # invalid: the answer ran into its limit

    client = FakeVisionClient(
        responders={"figure": answer},
        output_tokens=output_token_limit(
            MAIN_MODEL,
            LONG_RETRY_MAX_OUTPUT_TOKENS if roomy == "cut-off" else LONG_MAX_OUTPUT_TOKENS,
        ),
    )
    with options.using(ConversionOptions(long_descriptions=True, exam_mode=exam)):
        fix = describe(element(), PNG, client=client, settings=SETTINGS)
    assert fix.figure is not None and fix.figure.alt == ALT
    assert fix.status is Status.NEEDS_REVIEW and fix.review == "required"
    assert codes(fix) == {"picture_writing_lost"}
    assert fix.calls[-1].outcome == "ok" and all(c.outcome != "ok" for c in fix.calls[:-1])


def cut_off_then(answer: dict) -> FakeVisionClient:
    """A client whose first long answer ends at its limit and whose roomy one is `answer`."""
    return FakeVisionClient(
        responders={
            "figure": lambda request: (
                answer
                if request.max_output_tokens == LONG_RETRY_MAX_OUTPUT_TOKENS
                else {"cut": "off"}
            )
        },
        output_tokens=output_token_limit(MAIN_MODEL, LONG_MAX_OUTPUT_TOKENS),
    )


def crop() -> bytes:
    return pymupdf.Pixmap(pymupdf.csRGB, 40, 20, bytes([90] * 40 * 20 * 3), False).tobytes("png")


def student_page(fix: Fix) -> str:
    """The student file's HTML for a figure's fix (every table cell of it, the folded details
    included)."""
    return render_html(
        title="T", lang="en", elements=[element()], fixes=[fix], crops={"p1-e5": crop()}
    )


HEADED = [["Trial", "", ""], ["Acid", "pKa", "Rate"], ["HCl", "-7", r"\(\pi r^2\)"]]
GLOSSARY = [[f"term {c}" for c in range(61)], ["x‮" for _ in range(61)]]
STRAY_CLOSER = [[f"term {c}" for c in range(61)], ["x\\)" for _ in range(61)]]
TITLE = "Table 2: Results of the trial"
NOTES = "Table 3. Densities of common metals; values at 20 °C.\nSource: CRC Handbook; 2019 edition."
# a formula that does not convert is unreadable: the cell is never written as its LaTeX
NOT_MATHS = "\\(\\notacommand{x}\\)"
# four short lines of notes, three of them with the same number of parts: never the table
BLOCK = (
    "Table 3. Densities of common metals.\nSource: CRC Handbook; 2019 edition.\n"
    "Values at 20 °C; pressure 1 atm.\nUncertainty ±0.01; see text."
)
# a header over two units, and a row group over two rows: merged cells written as `""`
DENSITIES = [
    ["Metal", "Density", ""],
    ["", "(g/cm3)", "(kg/m3)"],
    ["Iron", "7.87", "7870"],
    ["Copper", "8.96", "8960"],
]
ALKALI = [
    ["Group", "Metal", "Melts"],
    ["Alkali", "Na", "98"],
    ["", "K", "63"],
    ["Noble", "He", "-272"],
]
# a blank in a column of numbers is a missing value, not a merge with the value above
BLANK_NUMBER = [["x (m)", "y (m)"], ["1.0", "2.0"], ["", "3.0"], ["2.0", "4.0"]]
LARGE = [[f"col {c}" for c in range(11)], *[[f"{r}.{c}" for c in range(11)] for r in range(70)]]
# the same 71 rows with one formula that is never closed: too big for a grid, unreadable as text
LARGE_UNCLOSED = [*LARGE[:-1], [*LARGE[-1][:-1], r"\(\frac{1}{3\)"]]
# the values of a chart with maths in them: marked formulas, a command
MATHS_VALUES = [["t (s)", "rate"], [r"\(\frac{1}{2}\)", r"\(10^3\)"], ["2", r"\alpha"]]
SMALL = [["Month", "Colour"], ["May", "red"]]
NAME_VALUE = [["Name", "Value"], ["mass", "2 kg"]]
GAP = [[f"term {c}" for c in range(61)], ["", *[f"x{c}" for c in range(1, 61)]]]
VALUES = [HEADER, *ROWS]


# notation the model did not mark is its plain text, written exactly as given
UNMARKED = ("n^2", "H_2O", "Ca(OH)_2", "max_len", "__init__", "____")


def note_cell(cell: str) -> list[list[str]]:
    """A two-column table with `cell` as the note of its one row."""
    return [["Name", "Note"], ["mass", cell]]


def column(*cells: str) -> list[list[str]]:
    """A two-column table with each of `cells` as the note of its own row."""
    return [["Name", "Note"], *[[f"item {i}", cell] for i, cell in enumerate(cells)]]


def tags(page: str, name: str) -> dict[str, str]:
    """The cells of a kind (`th` or `td`) in a student page, by text: their attributes."""
    return {text: attrs for attrs, text in re.findall(rf"<{name}([^>]*)>([^<]*)</{name}>", page)}


@pytest.mark.parametrize(
    ("figure_type", "field", "rows", "header_rows", "title", "shows", "decision", "printed"),
    [
        ("table_image", "table", HEADED, 2, TITLE, "<math", False, False),  # two headers, a formula
        ("table_image", "table", GLOSSARY, 1, TITLE, "term 60: x", False, False),  # row by row
        ("table_image", "table", NAME_VALUE, 2, TITLE, "mass; 2 kg", False, False),  # headers cover
        ("table_image", "table", [["1", "2"], ["3", "4"]], 0, TITLE, "3; 4", False, False),
        ("table_image", "table", note_cell("$x^2$"), 1, TITLE, "<math", False, False),
        ("table_image", "table", note_cell("$$x^2$$"), 1, TITLE, "<math", False, False),
        ("table_image", "table", note_cell("$$ x^2 $$"), 1, TITLE, "<math", False, False),
        ("table_image", "table", note_cell(r"$x^2$ and \(y\)"), 1, TITLE, " and ", False, False),
        ("table_image", "table", GAP, 1, TITLE, "term 1: x1", False, False),  # a gap is left out
        ("table_image", "table", note_cell(r"~5 \(\mu\)m"), 1, TITLE, "</math>5 ", False, False),
        ("table_image", "table", SMALL, 1, TITLE, "red", False, False),
        ("table_image", "table", LARGE, 1, TITLE, "69.10", False, False),  # 71 rows
        ("table_image", "data_table", LARGE, 1, TITLE, "69.10", False, False),  # the chart field
        ("table_image", "table", note_cell(r"\(50\%\)"), 1, TITLE, "50%", False, False),
        ("table_image", "table", note_cell(r"5\,000"), 1, TITLE, "5000", False, False),
        ("table_image", "table", note_cell("$5-$10"), 1, TITLE, "$5-$10", False, False),  # prices
        ("table_image", "table", note_cell(NOT_MATHS), 1, TITLE, "", True, False),  # no conversion
        ("table_image", "table", column(*UNMARKED), 1, TITLE, UNMARKED, False, False),  # as given
        ("table_image", "table", column(r"\(H_2O\)", r"\(CO_2\)"), 1, TITLE, "<msub", False, False),
        ("table_image", "table", note_cell(r"\alpha"), 1, TITLE, "<math", False, False),
        ("table_image", "table", note_cell(r"C:\temp"), 1, TITLE, r"C:\temp", False, False),
        ("table_image", "table", note_cell(r"\text{N/A}"), 1, TITLE, "N/A", False, False),
        ("table_image", "table", note_cell(r"A \ B"), 1, TITLE, "", True, False),  # no command
        ("table_image", "table", note_cell("[unclear] kg"), 1, TITLE, "", True, False),
        ("text_image", "table", None, None, "Solve it: [unclear] x = 4 for the speed.",
         "", True, False),  # a marker in a transcription
        ("chart", "table", None, None, f"{LONG} The label is [unclear].", "", True, False),
        ("chart", "data_table", [HEADER, ["0.50", "[unclear]"]], 1, LONG, "", True, True),
        ("chart", "table", VALUES, 0, LONG, "0.50; 525", False, True),  # not one header row
        ("table_image", "table", note_cell(r"\(\frac{1}{2}"), 1, TITLE, "", True, False),  # open
        ("table_image", "table", LARGE_UNCLOSED, 1, TITLE, "", True, False),  # unclosed, as text
        ("table_image", "table", STRAY_CLOSER, 1, TITLE, "", True, False),
        ("table_image", "data_table", None, None, TITLE, "", True, False),  # a title is no table
        ("table_image", "table", None, None, NOTES, "", True, False),  # nor are title and notes
        ("table_image", "table", None, None, BLOCK, "", True, False),  # nor four lines of notes
        ("table_image", "table", [["word " * 20] * 61] * 30, 1, "", "", True, False),  # too big
        ("text_image", "data_table", VALUES, 1, TITLE, "525", False, False),  # a table in text
        ("diagram", "data_table", VALUES, 1, LONG, "525", False, True),  # a diagram's values
        ("chart", "data_table", MATHS_VALUES, 1, LONG, "<math", False, True),  # maths in values
        ("chart", "table", VALUES, 1, LONG, "", False, False),  # `table` of a chart: its values
    ],
    ids=[
        "grid", "too-wide", "headers-cover", "no-headers", "dollar-maths", "display-dollar-maths",
        "display-dollar-spaced",
        "dollar-and-formula",
        "empty-value", "awkward-cell", "small", "large", "large-in-data-table", "marked-escape",
        "digit-group", "price-range", "maths-fails", "unmarked-as-given", "marked-subscripts",
        "command", "path", "unmarked-text", "backslash",
        "unclear-in-a-cell", "unclear-in-a-transcription", "unclear-in-a-chart-description",
        "unclear-in-a-chart-cell",
        "chart-table-without-one-header-row", "unclosed-formula", "unclosed-as-text",
        "stray-closer", "title-only", "title-and-notes", "four-lines-of-notes", "big",
        "text-image-data-table", "diagram-data-table", "chart-values-maths", "chart-table-field",
    ],
)  # fmt: skip
def test_a_table_in_a_picture_is_delivered_as_its_table_or_read_out_or_a_decision(
    long_on, figure_type, field, rows, header_rows, title, shows, decision, printed
):
    """The table of a picture, in either field the model may use, is the table step's own grid
    in the student file; every cell goes through one rule: its maths is maths (marked, `$..$`
    with maths in it, or a backslash command), its words are words (notation the model did not
    mark is written as given, never guessed into maths), and what is neither (a formula that
    does not convert, a backslash that is no command) is never written raw. A table with such a
    cell, or too big, is read out row by row in the long
    description; with such a cell there too a person is asked, never silently. The cells of a
    chart or a diagram are values, printed only as the model says."""
    answer = long(figure_type=figure_type, table=False, long_description=title)
    answer["values_printed"] = printed
    if rows and field == "table":
        answer["table"] = picture_of_table(rows, header_rows)
    elif rows:  # the chart field's first row is always its heading
        answer["data_table"] = {"header": rows[0], "rows": rows[1:]}
    fix, _ = run(answer, element(text=None))  # a raster picture
    assert fix.figure is not None
    assert (fix.status is Status.NEEDS_REVIEW) is decision
    assert (codes(fix) == {"picture_writing_lost"}) is decision
    page = student_page(fix)
    shows = (shows,) if isinstance(shows, str) else shows
    assert all(shown in page for shown in shows)
    if decision:
        # (a decision's proposal is the table's rows as the model gave them, for a person to
        # correct: a draft that is held back, never the student's file)
        if rows and field == "table" and fix.figure.data_table is None and len(str(rows)) < 5000:
            assert rows[1][0] in (fix.figure.long_description or "")
    else:
        assert "‮" not in page and "x\\)" not in page  # nothing invisible, no stray closer
        for raw in ("\\", "^", "∧", "$"):
            assert any(raw in shown for shown in shows) or raw not in page, raw  # no raw LaTeX
        if not any("_" in shown for shown in shows):
            assert not re.search(r"[A-Za-z]_[0-9]", page)  # one rule for a column: no `_2` left
    if figure_type == "chart" and header_rows == 0:
        assert "Position (m): 525" not in page  # the first row is not read as headings
    if figure_type in {"chart", "diagram"} and not printed:
        assert fix.figure.data_basis != "printed"  # the model's `values_printed=false` stands
    if figure_type == "text_image":
        assert fix.figure.transcribed  # its writing stays its transcription beside a table
    if figure_type == "table_image":
        notices = [n.code for n in from_fixes([element()], [fix], long_descriptions=True)]
        assert notices == []  # delivered, or a decision that holds its notice back


@pytest.mark.parametrize(
    ("rows", "header_rows", "label", "attribute"),
    [
        (DENSITIES, 2, "Density", "colspan"),
        (ALKALI, 1, "Alkali", "rowspan"),
        (BLANK_NUMBER, 1, "", None),
    ],
    ids=["two-level-header", "row-group", "blank-number"],
)
def test_the_merged_cells_of_a_picture_of_a_table_label_the_cells_they_cover(
    long_on, rows, header_rows, label, attribute
):
    """A header written once over several columns, and a row group written once over several
    rows (the cells they cover are empty strings), are merged cells in the student file, so a
    screen reader says the header of every cell they cover. A blank in a column of numbers is
    an empty cell: it never takes the value above it."""
    answer = long(
        figure_type="table_image",
        table=False,
        long_description=TITLE,
        values_printed=False,
        picture=picture_of_table(rows, header_rows),
    )
    fix, _ = run(answer, element(text=None))
    assert fix.status is Status.ACCEPTED
    page = tags(student_page(fix), "td")
    if attribute:
        assert f'{attribute}="2"' in tags(student_page(fix), "th")[label]
    else:
        assert not any("rowspan" in attrs for attrs in page.values())
        assert "" in page  # the blank is a cell of its own


def test_a_picture_of_a_table_too_long_for_one_answer_is_delivered_by_the_second(long_on):
    table = picture_of_table(
        [[f"col {c}" for c in range(10)], *[[f"{r}.{c}" for c in range(10)] for r in range(70)]]
    )
    fix = describe(
        element(text=None),
        PNG,
        client=cut_off_then(long(figure_type="table_image", picture=table, long_description="")),
        settings=SETTINGS,
    )
    assert fix.status is Status.ACCEPTED and fix.review == "none"
    assert fix.figure is not None and fix.figure.data_table is not None
    assert "69.9" in student_page(fix)  # the last row's cells reach the student


def test_a_transcription_over_the_cap_is_dropped_and_a_person_is_asked(long_on):
    answer = long(
        figure_type="text_image",
        alt="Typed page of notes.",
        long_description="word " * (figure_details.TRANSCRIPTION_MAX_CHARS // 4),
        data_table=None,
    )
    fix, _ = run(answer)
    assert fix.figure is not None and fix.figure.long_description is None
    assert fix.status is Status.NEEDS_REVIEW and fix.review == "required"
    assert codes(fix) == {"picture_writing_lost"}  # (the notice waits for the decision)
    assert [n.code for n in from_fixes([element()], [fix], long_descriptions=True)] == []


def test_unclosed_formula_marks_cost_time_in_line_with_the_text(long_on):
    # Each unclosed `\(` once made the formula search scan to the end of the text.
    started = time.perf_counter()
    fix, _ = run(long(long_description="The curve rises " + "\\(" * 100_000, data_table=None))
    assert fix.figure is not None and time.perf_counter() - started < 5


def test_values_read_off_the_image_are_an_optional_extra_not_a_decision(long_on):
    # Additive extras never add a required decision: the table is kept on the fix,
    # offered on the review screen, and not written until a reviewer adds it.
    from readablestem.pipeline import figure_details

    # a raster chart (no PDF text in the region) whose values the model read off positions
    fix, _ = run(long(values_printed=False), element(text=None))
    assert fix.figure is not None and fix.figure.data_basis == "estimated"
    assert fix.status is Status.ACCEPTED and fix.review == "optional"
    assert codes(fix) == {"values_from_image"}
    assert fix.confidence == pytest.approx(0.93)  # the confidence is the model's, unchanged
    assert fix.figure.data_table is not None and fix.figure.data_basis == "estimated"
    assert figure_details.data_table_offered(fix.figure)
    assert not figure_details.data_table_shown(fix.figure)
    assert "525" not in student_page(fix)


# a bar chart with its axis ticks in the PDF's text and the values read off the bars: none of the
# table's numbers is in the text, yet the text has numbers of its own
BARS = {
    "header": ["Quarter", "Sales (k$)"],
    "rows": [["Q1", "12"], ["Q2", "27"], ["Q3", "33"], ["Q4", "38"]],
}


@pytest.mark.parametrize(
    ("region_text", "table", "reaches_student", "checked_by_a_person"),
    [
        (
            None,
            None,
            True,
            True,
        ),  # a raster picture: the model's word stands alone, so a note says so
        (
            LABELS,
            None,
            True,
            False,
        ),  # a PDF with text there that prints every number: held against it
        ("Position, d (m) 2400 2000 1600 0", None, False, False),  # numbers the PDF does not print
        ("Table 0", None, True, True),  # a lone number is no layer: the model's word stands
        ("Sales (k$) 0 10 20 30 40 Q1 Q2 Q3 Q4", BARS, False, False),  # ticks: values off the bars
    ],
    ids=[
        "raster",
        "text-has-the-numbers",
        "text-lacks-the-numbers",
        "a-lone-stray-number",
        "ticks",
    ],
)
def test_values_printed_in_a_picture_are_content_and_are_written(
    long_on, region_text, table, reaches_student, checked_by_a_person
):
    """A table of numbers the model copied from print in the picture is written into the student
    file; where the region's own text holds numbers (several, as axis ticks do) every number of
    the table must be in it, so values read off the bars are never written as print on the
    model's word; where the region holds none, or a lone one, nothing can hold the claim and an
    optional note asks for a check."""
    answer = long(values_printed=True, **({"data_table": table} if table else {}))
    fix, _ = run(answer, element(text=region_text))
    assert fix.figure is not None
    assert (fix.figure.data_basis == "printed") is reaches_student
    assert ("27" in student_page(fix) if table else "525" in student_page(fix)) is reaches_student
    assert fix.status is Status.ACCEPTED  # either way an extra, never a decision
    assert ("values_printed_unchecked" in codes(fix)) is checked_by_a_person


def test_a_picture_of_a_table_of_words_is_not_held_against_the_numbers_of_the_region(long_on):
    """A table with no numbers has nothing to check against the region's text (which here is
    the page's own numbering), so it is written as printed."""
    words = picture_of_table([["Month", "Colour"], ["May", "red"]])
    answer = long(figure_type="table_image", picture=words, long_description=TITLE)
    fix, _ = run(answer, element(text="Page 12 of 40"))
    assert fix.figure is not None and fix.figure.data_basis == "printed"
    assert "red" in student_page(fix) and fix.status is Status.ACCEPTED


BIG_VALUES = {"header": HEADER, "rows": [[str(r), str(r * 10)] for r in range(80)]}
# the same values with one cell that is a backslash and no command: it cannot be written
BIG_UNMARKED = {"header": HEADER, "rows": [*BIG_VALUES["rows"][:-1], ["79", r"A \ B"]]}
MARKUP = "See https://example.com/figure for the data behind this picture, <b>bold</b>."


@pytest.mark.parametrize(
    ("figure_type", "table", "printed", "shows", "decision", "description"),
    [
        ("diagram", {"header": HEADER, "rows": ROWS}, False, "", False, LONG),  # off the drawing
        ("chart", BIG_VALUES, False, "", False, LONG),  # too big, and read off the drawing
        ("chart", BIG_VALUES, True, "Position (m): 790", False, LONG),  # too big, printed: read out
        ("chart", BIG_UNMARKED, True, "", True, LONG),  # printed, too big and not readable
        ("chart", BIG_VALUES, True, "Position (m): 790", False, MARKUP),  # a description dropped
    ],
    ids=[
        "diagram-estimated", "too-big-estimated", "too-big-printed", "too-big-unreadable",
        "too-big-printed-with-a-markup-description",
    ],
)  # fmt: skip
def test_values_that_do_not_fit_a_data_table_are_dropped_if_estimated_else_read_out_or_asked(
    long_on, figure_type, table, printed, shows, decision, description
):
    """Values read off a drawing are an extra and are dropped when they do not fit. Values
    printed on the figure exist nowhere else: a table that does not fit (80 rows) is read out
    row by row into the long description, and only when that fails too is a person asked."""
    answer = long(
        figure_type=figure_type,
        data_table=table,
        values_printed=printed,
        long_description=description,
    )
    fix, _ = run(answer)
    assert fix.figure is not None and fix.figure.data_table is None
    assert "example.com" not in student_page(fix)  # a description that is markup is never written
    assert fix.figure.data_basis is None
    assert "figure.data_values" not in {c.name for c in fix.checks}
    assert (fix.status is Status.NEEDS_REVIEW) is decision
    assert (codes(fix) == {"picture_writing_lost"}) is decision
    assert shows in student_page(fix)


# ---------------------------------------------------------------------- numbers and grids


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        (f"{MINUS}0.50 and -0.5", ["-0.5", "-0.5"]),
        ("", []),
    ],
)
def test_numbers_are_read_the_same_way_from_tables_and_text(text, numbers):
    assert figure_details.numbers_in(text) == [Decimal(n) for n in numbers]


def test_a_data_grid_is_a_valid_table_with_headers():
    grid = figure_details.data_grid(HEADER, ROWS)
    assert grid is not None and grid_problems(grid) == []
    assert (grid.rows, grid.cols, grid.header_rows, grid.header_cols) == (4, 2, 1, 1)
    assert grid.source == "model" and grid.caption is None and grid.is_data
    headers = {(c.row, c.col): c.header for c in grid.cells}
    assert headers[(0, 0)] == headers[(0, 1)] == "col"
    assert headers[(1, 0)] == "row" and headers[(1, 1)] is None
    single = figure_details.data_grid(["Speed (m/s)"], [["3"], ["4"]])
    assert single is not None and single.header_cols == 0 and grid_problems(single) == []

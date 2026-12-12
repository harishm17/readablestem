"""Long descriptions, chart data tables and the colour-only flag (FEATURE_LONG_DESCRIPTIONS)
in the figure step, with FakeVisionClient: the option off sends exactly what it did
before; on, the long prompt, the figure's labels as fenced context, and the review tiers
of the content features (unsure description: a note; values read from the
image: a required decision; colour only: no change)."""

from __future__ import annotations

import re
import time
from decimal import Decimal

import pytest

from readablestem.config import MAIN_MODEL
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
from test_assemble_figures import png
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


def long(*, table=True, **kw) -> dict:
    answer = {
        **short(),
        "long_description": LONG,
        "long_description_unsure": False,
        "data_table": {"header": HEADER, "rows": ROWS} if table else None,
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


@pytest.mark.parametrize(
    ("answer_type", "stored"),
    [("text_image", ("text-image", "other")), ("table_image", ("table-image", "table_image"))],
)
@pytest.mark.parametrize("long_descriptions", [True, False], ids=["long-on", "long-off"])
def test_a_picture_of_writing_is_transcribed_or_noted(long_descriptions, answer_type, stored):
    """With long descriptions on, a `text_image` or `table_image` gets its transcription as the
    long description (a web address, a tag and a LaTeX command are its content, not markup) and
    no notice; with them off there is no transcription, and the figure has the notice (never a
    decision)."""
    fields = {"figure_type": answer_type, "alt": "Handwritten working for problem 3."}
    answer = (
        long(**fields, long_description=TRANSCRIPT, data_table=None, values_printed=False)
        if long_descriptions
        else short(**fields)  # the short prompt's schema has no long-description fields
    )
    with options.using(ConversionOptions(long_descriptions=long_descriptions)):
        fix, _ = run(answer)
    assert fix.figure is not None and fix.status is Status.ACCEPTED
    assert (fix.figure.role, fix.figure.figure_type) == stored
    assert (fix.figure.long_description == TRANSCRIPT) is long_descriptions
    assert fix.figure.transcribed is long_descriptions  # recorded on the figure
    found = from_fixes([element()], [fix], long_descriptions=long_descriptions)
    expected = [] if long_descriptions else ["picture_writing_not_transcribed"]
    assert [n.code for n in found] == expected


def test_a_doubted_copy_of_writing_goes_to_a_reviewer_not_dropped(long_on):
    answer = long(
        figure_type="text_image",
        alt="Handwritten working for problem 3.",
        confidence=0.2,
        long_description=TRANSCRIPT,
        long_description_unsure=True,
        data_table=None,
        values_printed=False,
    )
    fix, _ = run(answer)
    assert fix.status is Status.NEEDS_REVIEW and fix.figure is not None
    assert fix.figure.long_description == TRANSCRIPT and fix.figure.transcribed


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
def test_a_long_answer_cut_off_is_asked_again_with_room_then_with_the_short_prompt(exam):
    # Asked again once with room for a longer answer, then with the short prompt, and never also
    # sent to the fallback model. An exam keeps its own prompt. Nothing of a picture of writing
    # was kept, so a person is asked.
    limit = output_token_limit(MAIN_MODEL, LONG_RETRY_MAX_OUTPUT_TOKENS)
    client = FakeVisionClient(
        responders={
            # every long answer is cut off (invalid), the short one is whole
            "figure": lambda request: (
                short(figure_type="text_image")
                if request.max_output_tokens == MAX_OUTPUT_TOKENS
                else {"cut": "off"}
            )
        },
        output_tokens=limit,
    )
    with options.using(ConversionOptions(long_descriptions=True, exam_mode=exam)):
        fix = describe(element(), PNG, client=client, settings=SETTINGS)
    first, roomy, again = client.requests
    assert (first.max_output_tokens, roomy.max_output_tokens) == (
        LONG_MAX_OUTPUT_TOKENS,
        LONG_RETRY_MAX_OUTPUT_TOKENS,
    )
    assert first.prompt_version == roomy.prompt_version != again.prompt_version
    assert again.prompt_version.startswith("figure_exam" if exam else "figure-")
    assert fix.figure is not None and fix.figure.alt == ALT
    assert fix.status is Status.NEEDS_REVIEW and fix.review == "required"
    assert codes(fix) == {"picture_writing_lost"}
    assert {c.outcome for c in fix.calls} == {"invalid_output", "ok"}


def test_a_picture_of_a_table_too_long_for_one_answer_is_delivered_by_the_second(long_on):
    # The first answer ends at the limit; the second has room and its table is the picture's.
    rows = [[f"row {r}", *(f"{r}.{c}" for c in range(9))] for r in range(70)]
    table = {"header": [f"col {c}" for c in range(10)], "rows": rows}
    client = FakeVisionClient(
        responders={
            "figure": lambda request: (
                long(figure_type="table_image", data_table=table, long_description="")
                if request.max_output_tokens == LONG_RETRY_MAX_OUTPUT_TOKENS
                else {"cut": "off"}
            )
        },
        output_tokens=output_token_limit(MAIN_MODEL, LONG_MAX_OUTPUT_TOKENS),
    )
    fix = describe(element(text=None), PNG, client=client, settings=SETTINGS)
    assert [r.max_output_tokens for r in client.requests] == [
        LONG_MAX_OUTPUT_TOKENS,
        LONG_RETRY_MAX_OUTPUT_TOKENS,
    ]
    assert fix.status is Status.ACCEPTED and fix.review == "none"
    assert fix.figure is not None and fix.figure.data_table is not None
    assert (fix.figure.data_table.rows, fix.figure.data_table.cols) == (71, 10)
    assert "69.8" in student_page(fix)  # the last row's cells reach the student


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


def test_a_picture_of_a_table_is_a_table_and_one_that_is_not_usable_is_a_decision(long_on):
    rows = [[f"{r}", *(f"{r * c / 7:.4f}" for c in range(1, 10))] for r in range(70)]
    header = ["z", *(f"0.0{c}" for c in range(1, 10))]
    whole, _ = run(
        long(
            figure_type="table_image",
            data_table={"header": header, "rows": rows},
            long_description="",
        ),
        element(text=None),  # a raster picture
    )
    assert whole.status is Status.ACCEPTED and whole.review == "none"
    assert whole.figure is not None and whole.figure.role == "table-image"
    assert whole.figure.data_basis == "printed" and figure_details.data_table_shown(whole.figure)
    assert "9.8571" in student_page(whole)
    assert from_fixes([element()], [whole], long_descriptions=True) == []
    # a table whose rows do not line up has no grid, and nothing else holds its content
    ragged = {"header": header, "rows": [rows[0][:-1], *rows[1:]]}
    answer = long(figure_type="table_image", data_table=ragged, long_description="")
    lost, _ = run(answer, element(text=None))
    assert lost.status is Status.NEEDS_REVIEW and codes(lost) == {"picture_writing_lost"}


def test_unclosed_formula_marks_cost_time_in_line_with_the_text(long_on):
    # Each unclosed `\(` once made the formula search scan to the end of the text.
    started = time.perf_counter()
    fix, _ = run(long(long_description="The curve rises " + "\\(" * 100_000, data_table=None))
    assert fix.figure is not None and time.perf_counter() - started < 5


def student_page(fix: Fix) -> str:
    """The student file's HTML for a figure's fix (every table cell of it, the folded details
    included)."""
    return render_html(
        title="T",
        lang="en",
        elements=[element()],
        fixes=[fix],
        crops={"p1-e5": png()},
    )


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


@pytest.mark.parametrize(
    ("region_text", "reaches_student"),
    [
        (None, True),  # a raster picture: no text layer, the model's reading of print stands
        (LABELS, True),  # a PDF with text there that prints every number
        ("Position, d (m) 2400 2000 1600", False),  # numbers the PDF does not print there
    ],
    ids=["raster", "text-has-the-numbers", "text-lacks-the-numbers"],
)
def test_values_printed_in_a_picture_are_content_and_are_written(
    long_on, region_text, reaches_student
):
    """A table of numbers the model copied from print in the picture is written into the student
    file (a raster picture has no text layer to hold it against); where the PDF has numbers in
    the region the claim must also hold against them."""
    fix, _ = run(long(values_printed=True), element(text=region_text))
    assert fix.figure is not None
    assert (fix.figure.data_basis == "printed") is reaches_student
    assert ("525" in student_page(fix)) is reaches_student
    assert fix.status is Status.ACCEPTED  # either way an extra, never a decision


@pytest.mark.parametrize(
    ("figure_type", "table"),
    [
        ("diagram", {"header": HEADER, "rows": ROWS}),
    ],
)
def test_a_table_that_is_not_a_charts_values_is_dropped(long_on, figure_type, table):
    fix, _ = run(long(figure_type=figure_type, data_table=table))
    assert fix.figure is not None and fix.figure.data_table is None
    assert fix.figure.data_basis is None
    assert "figure.data_values" not in {c.name for c in fix.checks}
    assert fix.status is Status.ACCEPTED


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

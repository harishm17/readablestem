"""The figure card on the review screen with long descriptions on: the long description to
read and edit; a chart data table whose values were read from the image offered as an
optional extra ("Add the data table"), never the decision; a table in the student file
shown as students get it, with "Remove the data table"; Accept and Reject as for any
figure. Uses the real-shaped document of fixtures.web.review_doc, with its figure
(decision 2, p1-e6: its alt text needs a decision) given a long description and a data
table whose values were read from the image."""

from __future__ import annotations

import re

import pytest

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, fetch, job_id_from, login, upload
from readablestem.core.types import Check, ConversionOutput, FigureFix, ModelCall, Status
from readablestem.models.prompts import load_prompt
from readablestem.pipeline import figure_details
from readablestem.pipeline.figure_step import LONG_PROMPT_NAME
from test_web_review_split import panel, post, screen, stored, text_of

ALT = "A car on a road between a house and a school."
LONG = (
    "Diagram of a road from a house on the left to a school on the right.\n"
    "A car is drawn halfway along the road, moving towards the school."
)
VALUES = Check(
    name="figure.data_values", passed=False, severity="warning", code="values_from_image"
)


def described_output(*, added: bool = False) -> ConversionOutput:
    output = review_output()
    fix = output.result.fix_for("p1-e6")
    assert fix is not None
    fix.figure = FigureFix(
        figure_type="chart",
        alt=ALT,
        long_description=LONG,
        data_table=figure_details.data_grid(
            ["Time (min)", "Distance (km)"], [["0", "0"], ["5", "1.5"], ["10", "3"]]
        ),
        data_values_from_text=False,
        data_table_added=added,
    )
    fix.checks = [VALUES]
    return output


def _card(tmp_path, output: ConversionOutput):
    env = WebEnv(tmp_path)
    env.converter.output = output
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


@pytest.fixture
def card(tmp_path):
    """The table read from the image, not added: offered on the card."""
    yield from _card(tmp_path, described_output())


@pytest.fixture
def added(tmp_path):
    """The same table, already added by a reviewer: in the student file."""
    yield from _card(tmp_path, described_output(added=True))


def optional_output() -> ConversionOutput:
    """The figure accepted automatically, its only note the table read from the image
    (the tier the figure step gives it: optional, never a decision)."""
    output = described_output()
    fix = output.result.fix_for("p1-e6")
    assert fix is not None
    fix.status, fix.review, fix.confidence = Status.ACCEPTED, "optional", 0.93
    return output


@pytest.fixture
def optional(tmp_path):
    yield from _card(tmp_path, optional_output())


def figure_card(env) -> str:
    return panel(screen(env, "?item=p1-e6"))


def download(env) -> str:
    return fetch(env.browser, f"/jobs/{env.job_id}/download").text


SHOWN = {"alt": ALT, "long_description": LONG}


# ---------------------------------------------------------------------- what is shown


def missing_output() -> ConversionOutput:
    """The figure as a chart described with long descriptions on, left without one (the
    notice `long_description_missing`)."""
    output = review_output()
    fix = output.result.fix_for("p1-e6")
    assert fix is not None
    fix.figure = FigureFix(figure_type="chart", alt=ALT)
    version = load_prompt(LONG_PROMPT_NAME).version
    call = ModelCall(step="figure", model="gpt-6.1-sol", prompt_version=version)
    fix.calls = [call]
    return output


def test_a_chart_left_without_one_offers_an_empty_field_to_write_it(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = missing_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        body = figure_card(env)
        textarea = re.search(r'<textarea id="longdesc-p1-e6"[^>]*>([^<]*)</textarea>', body)
        assert textarea and textarea.group(1) == ""
        assert "remove_data_table" not in body and "<table" not in body
        # Accept with the box left empty is no change; with text in it, Save edit first.
        assert post(env, "p1-e6", action="accept", alt=ALT, long_description="").status_code == 303
        fix = stored(env).fix_for("p1-e6")
        assert fix is not None and fix.figure is not None
        assert fix.figure.long_description is None
        response = post(env, "p1-e6", action="edit", alt=ALT, long_description=LONG)
        assert response.status_code == 303
        fix = stored(env).fix_for("p1-e6")
        assert fix is not None and fix.figure is not None
        assert fix.figure.long_description == LONG
        assert "Description of Figure 1</summary>" in download(env)


def writing_output() -> ConversionOutput:
    """A picture of writing the step did not transcribe (the notice
    `picture_writing_not_transcribed`)."""
    output = review_output()
    fix = output.result.fix_for("p1-e6")
    assert fix is not None
    fix.figure = FigureFix(role="text-image", alt="A photo of handwritten working.")
    return output


def test_a_reviewers_text_for_a_picture_of_writing_is_recorded_as_its_text(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = writing_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        alt = "A photo of handwritten working."
        # an edit of the alt text alone is not a transcription
        assert post(env, "p1-e6", action="edit", alt=alt + " Two lines.").status_code == 303
        fix = stored(env).fix_for("p1-e6")
        assert fix is not None and fix.figure is not None and not fix.figure.transcribed
        # the text of the writing is
        response = post(env, "p1-e6", action="edit", alt=alt, long_description="x = 4")
        assert response.status_code == 303
        fix = stored(env).fix_for("p1-e6")
        assert fix is not None and fix.figure is not None and fix.figure.transcribed
        assert "Text of Figure 1" in download(env)  # the details say it is the picture's text
        # an emptied box removes it (a form sends the box empty, not left out)
        assert post(env, "p1-e6", action="edit", alt=alt, long_description="").status_code == 303
        fix = stored(env).fix_for("p1-e6")
        assert fix is not None and fix.figure is not None
        assert fix.figure.long_description is None and not fix.figure.transcribed


def lost_table_output() -> ConversionOutput:
    """A picture of a table that could not be copied out: the decision `picture_writing_lost`,
    its proposal the model's rows as given (a cell with a backslash that is no command)."""
    output = review_output()
    fix = output.result.fix_for("p1-e6")
    assert fix is not None
    fix.figure = FigureFix(
        role="table-image",
        figure_type="other",
        alt="A table of items and counts.",
        long_description="Item: bolts; Count: A \\ B",
    )
    fix.checks = [
        Check(
            name="figure.transcription",
            passed=False,
            severity="warning",
            code="picture_writing_lost",
        )
    ]
    fix.status, fix.review = Status.NEEDS_REVIEW, "required"
    return output


def test_a_lost_copy_of_a_picture_cannot_be_accepted_as_it_is_or_reach_a_draft(tmp_path):
    """The model's uncorrected rows are a proposal for a person: the card offers no Accept, a
    forced Accept is refused, no draft holds them, and "Save, decide later" decides nothing (the
    decision stays open, nothing reaches a draft, an unchanged one is refused). Only "Save and
    accept" closes it, with the long description in the form and no `[unclear]` left in it, and
    then writes the reviewer's text; once decided, "Save, decide later" is refused."""
    env = WebEnv(tmp_path)
    env.converter.output = lost_table_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        body = figure_card(env)
        assert 'value="accept"' not in body and "A \\ B" in body  # to correct, in the box
        proposal = {
            "alt": "A table of items and counts.",
            "long_description": "Item: bolts; Count: A \\ B",
        }
        assert post(env, "p1-e6", action="accept", **proposal).status_code == 422
        assert "Count" not in download(env)  # no draft has the rows
        fix = stored(env).fix_for("p1-e6")
        assert fix is not None and fix.status is Status.NEEDS_REVIEW
        # "Save, decide later": unchanged is refused; corrected it is saved and still open
        assert post(env, "p1-e6", action="save", **proposal).status_code == 422
        saved = post(env, "p1-e6", action="save", **proposal | {"long_description": "Item: bolts"})
        assert saved.status_code == 303
        fix = stored(env).fix_for("p1-e6")
        assert fix is not None and fix.status is Status.NEEDS_REVIEW and not fix.reviewed
        assert any(c.code == "picture_writing_lost" and not c.passed for c in fix.checks)
        assert 'value="accept"' not in figure_card(env) and "bolts" not in download(env)
        # "Save and accept" is refused with the field missing or `[unclear]` left in the box
        assert post(env, "p1-e6", action="edit", alt=proposal["alt"]).status_code == 422
        unclear = proposal | {"long_description": "Item: bolts; Count: [unclear]"}
        assert post(env, "p1-e6", action="edit", **unclear).status_code == 422
        fix = stored(env).fix_for("p1-e6")
        assert (
            fix is not None and fix.status is Status.NEEDS_REVIEW and "bolts" not in download(env)
        )
        assert post(env, "p1-e6", action="edit", **proposal).status_code == 303
        fix = stored(env).fix_for("p1-e6")
        assert fix is not None and fix.status is Status.EDITED and not fix.failed_checks
        assert fix.figure is not None and fix.figure.transcribed
        assert "Count" in download(env)
        # a decided figure has nothing to keep open: a stale "Save, decide later" is refused
        later = proposal | {"long_description": "Item: nuts"}
        assert post(env, "p1-e6", action="save", **later).status_code == 422


# ---------------------------------------------------------------------- decisions


def test_accept_keeps_the_offered_table_out_of_the_student_file(card):
    assert post(card, "p1-e6", action="accept", **SHOWN).status_code == 303
    fix = stored(card).fix_for("p1-e6")
    assert fix is not None and fix.status is Status.ACCEPTED and fix.reviewed
    assert fix.figure is not None and fix.figure.data_table is not None  # still offered
    assert fix.figure.data_basis == "estimated"
    html = download(card)
    assert "Description of Figure 1</summary>" in html
    assert "<table" not in html


def test_add_the_data_table_puts_it_in_the_file_and_keeps_the_decision_open(card):
    response = post(card, "p1-e6", action="add_data_table")
    assert response.status_code == 303
    assert response.headers["location"].endswith("?item=p1-e6")  # stays on the figure
    fix = stored(card).fix_for("p1-e6")
    assert fix is not None and fix.figure is not None and fix.figure.data_basis == "reviewed"
    # The alt text still waits for its decision: adding the table decides nothing else.
    assert fix.status is Status.NEEDS_REVIEW and not fix.reviewed
    page = screen(card, "?item=p1-e6")
    assert "The data table was added" in text_of(page)
    html = download(card)
    assert "Data read from Figure 1; the values are approximate</caption>" in html
    body = panel(page)
    assert "add_data_table" not in body and "Remove the data table" in body
    # Asking again changes nothing and says why.
    again = post(card, "p1-e6", action="add_data_table")
    assert again.status_code == 422
    assert "There is no data table to add" in text_of(again.text)


def test_a_structured_description_and_facts_are_saved_and_a_bad_formula_is_not(card):
    # A reviewer's description may hold a list and maths; markup in it is only words, written
    # escaped; a formula that is not maths is refused and the words are shown again.
    typed = (
        "Shows <b>speed</b> as \\(v = d / t\\).\n"
        "\u2022 The line starts at the origin.\n"
        "\u2022 It ends at \\(t = 10\\)."
    )
    ok = post(
        card,
        "p1-e6",
        action="edit",
        alt=ALT,
        long_description=typed,
        facts="Start at 0\nEnd at 3 km",
    )
    assert ok.status_code == 303
    fix = stored(card).fix_for("p1-e6")
    assert fix is not None and fix.figure is not None
    assert [f.text for f in fix.figure.facts] == ["Start at 0", "End at 3 km"]
    assert [f.basis for f in fix.figure.facts] == ["reviewed", "reviewed"]  # the reviewer's own
    html = download(card)
    assert "&lt;b&gt;speed&lt;/b&gt;" in html and "<b>" not in html
    assert "<math" in html and "<ul>" in html and '<ul class="figure-facts">' in html

    bad = post(card, "p1-e6", action="edit", alt=ALT, long_description="Speed is \\(\\frac{\\)")
    assert bad.status_code == 422
    assert re.search(r'<textarea id="longdesc-p1-e6"[^>]*aria-invalid="true"', panel(bad.text))
    kept = stored(card).fix_for("p1-e6")
    assert kept is not None and kept.figure is not None
    assert kept.figure.long_description == figure_details.clean_long_description(typed)

    # a pasted page of formulas is refused before any is converted (each is worked out again
    # every time the page is drawn)
    many = " ".join(f"\\(a_{{{n}}}\\)" for n in range(figure_details.MAX_FORMULAS + 1))
    for field in ("long_description", "facts"):
        flood = post(card, "p1-e6", action="edit", alt=ALT, **{field: many})
        assert flood.status_code == 422
    kept = stored(card).fix_for("p1-e6")
    assert kept is not None and kept.figure is not None
    assert kept.figure.long_description == figure_details.clean_long_description(typed)

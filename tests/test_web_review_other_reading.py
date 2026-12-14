"""The review card of an equation the page reader and the crop read differently
(`web.reading_chips`, T8): the other reading beside the proposal (rendered, and how it is said),
why the item is asked, one button for the whole of it and chips for the symbols that differ.
They are ordinary edits (checked, audited with their origin, undoable), nothing is chosen for the
person, and nothing shows after the LaTeX changed.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, fetch, job_id_from, login, token, upload
from image_page_support import block, scan_pdf, text
from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import Check, EquationFix, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import equation_step, run
from readablestem.web import record
from readablestem.web.db import Event, ReviewEdit, session_scope
from readablestem.web.review import CHOICE_KEY, WITNESS_KEY, WITNESS_ORIGIN
from test_web_review_split import screen, section, stored

ID = "p2-e2"
CROP = {"is_equation": True, "latex": "a + b = d", "confidence": 0.9}
PROPOSAL = "x + y = 2"


def reader_output(other: str = "x + y = 3", *, text=None):
    """A document whose equation the page reader read as the proposal and the crop read
    differently (`other`). `text`: the PDF's text for the equation; by default the fixture's own
    is dropped (no text layer to compare with), so a choice is checked like any edit and
    passes."""
    output = review_output()
    next(e for e in output.result.elements if e.id == ID).text = text
    fix = next(f for f in output.result.fixes if f.element_id == ID)
    mathml, _ = equation_step._convert(PROPOSAL, "block")
    fix.status, fix.review, fix.confidence = Status.NEEDS_REVIEW, "required", 0.9
    fix.equation = EquationFix(
        latex=PROPOSAL, mathml=mathml or "", speech="x plus y equals 2", display="block",
        other_latex=other, other_source="crop",
    )  # fmt: skip
    fix.checks = [
        Check(
            name=equation_step.PAGE_READING,
            passed=False,
            severity="warning",
            code=equation_step.READER_CROP_CODE,
        )
    ]
    return output


def open_env(tmp_path, output, **settings):
    """A running site with `output` converted and its review open to ID; returns the env and
    the context to close."""
    env = WebEnv(tmp_path, **settings)
    env.converter.output = output
    running = env.running()
    client = running.__enter__()
    env.allow(ALICE)
    login(client, ALICE)
    env.browser = client
    env.job_id = job_id_from(upload(client, review_pdf()))
    env.run_worker()
    return env, running


@pytest.fixture
def other_reading_env(tmp_path):
    env, running = open_env(tmp_path, reader_output())
    yield env
    running.__exit__(None, None, None)


def case(tmp_path, output, **settings):
    """For a test that needs its own output: `with case(...) as env`."""
    env, running = open_env(tmp_path, output, **settings)

    class Opened:
        def __enter__(self):
            return env

        def __exit__(self, *exc):
            return running.__exit__(*exc)

    return Opened()


def card(env) -> str:
    return section(screen(env, f"?item={ID}"), 'id="decision"', 'class="optional-area"')


def pick(env, latex: str, origin: str = WITNESS_ORIGIN):
    page = screen(env, f"?item={ID}")
    version = re.search(r'name="version" value="(\d+)"', page).group(1)  # type: ignore[union-attr]
    return env.browser.post(
        f"/jobs/{env.job_id}/review/{ID}",
        data={
            "csrf_token": token(env.browser, f"/jobs/{env.job_id}/review"),
            "view": "split",
            "version": version,
            "action": "edit",
            "origin": origin,
            "latex": latex,
        },
    )


def other(body: str) -> str:
    return section(body, '<section class="chips other-reading"', "</section>")


# --------------------------------------------------------------------------- choosing


def test_choosing_the_other_reading_is_an_ordinary_audited_undoable_edit(other_reading_env):
    assert pick(other_reading_env, "x + y = 3").status_code in (200, 303)
    fix = stored(other_reading_env).fix_for(ID)
    assert fix is not None and fix.status is Status.EDITED and fix.reviewed
    assert fix.equation.latex == "x + y = 3" and "<math" in fix.equation.mathml  # type: ignore[union-attr]
    assert fix.equation.other_latex is None  # type: ignore[union-attr]
    with session_scope(other_reading_env.ctx.factory) as session:
        [edit] = [e for e in session.scalars(select(ReviewEdit)).all() if e.element_id == ID]
    assert edit.action == "edit" and edit.after.get(WITNESS_KEY) is True
    assert CHOICE_KEY not in edit.after
    assert record.WITNESS_WORDS == "Edited: chose the other reading of this equation"
    assert "other-reading" not in card(other_reading_env)  # hidden once decided
    page = screen(other_reading_env, f"?item={ID}")
    version = re.search(r'name="version" value="(\d+)"', page).group(1)  # type: ignore[union-attr]
    undone = other_reading_env.browser.post(
        f"/jobs/{other_reading_env.job_id}/undo",
        data={
            "csrf_token": token(
                other_reading_env.browser, f"/jobs/{other_reading_env.job_id}/review"
            ),
            "version": version,
            "view": "split",
        },
    )
    assert undone.status_code in (200, 303)
    back = stored(other_reading_env).fix_for(ID)
    assert back is not None and back.status is Status.NEEDS_REVIEW
    assert back.equation.latex == PROPOSAL  # type: ignore[union-attr]
    assert "other-reading" in card(other_reading_env)  # open again, with its other reading


def test_a_choice_the_pdfs_text_contradicts_is_refused_like_a_typed_edit_with_the_same_way_on(
    tmp_path,
):
    with case(tmp_path, reader_output(text=PROPOSAL)) as env:
        refused = pick(env, "x + y = 3")
        assert refused.status_code == 422
        assert "Use my edit anyway" in refused.text  # the usual way on, with the LaTeX in the box
        fix = stored(env).fix_for(ID)
        assert fix is not None and fix.status is Status.NEEDS_REVIEW  # nothing was saved


def test_a_scans_display_is_the_readers_and_the_crops_reading_is_the_other_one_to_choose(tmp_path):
    """On a page without a text layer the page reader's reading of a display is what the student
    gets (the struck term kept), and where the crop's reading differs the reviewer sees it and
    can take it, with the reader on; the record says it was the choice
    of the other reading, and the outcome says whose it was."""
    answer = (
        "<page_html>"
        '<p data-src="box:100,100,500,160">So \\[\\cancel{a} + b = c\\] holds.</p>'
        '</page_html><page_report>{"left_out": [], "unreadable": []}</page_report>'
    )
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
        text_responders={"page_reader": lambda request: answer},
        responders={
            "equation": lambda request: CROP,
            "image_page": lambda request: {"blocks": [block("paragraph", runs=[text("Hi")])]},
        },
    )  # fmt: skip
    config = {
        "model_provider": "anthropic",
        "feature_image_pages": True,
        "feature_page_reader": True,
        "page_reader_scans": True,  # (the page is a scan)
    }
    output = run.convert_pdf(scan_pdf(), settings=Settings(_env_file=None, **config), client=fake)  # type: ignore[call-arg]
    env = WebEnv(tmp_path, **config)
    env.converter.output = output
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, scan_pdf(), image_pages=True))
        env.run_worker()
        student = fetch(client, f"/jobs/{env.job_id}/download").text
        assert "<menclose" in student  # the reader's struck term, which the crop's reading lacks
        [fix] = [f for f in stored(env).fixes if f.equation and f.equation.other_latex]
        card_html = section(
            screen(env, f"?item={fix.element_id}"), 'id="decision"', 'class="optional-area"'
        )
        assert "Use the other reading" in other(card_html)
        assert "a + b = d" in other(card_html)  # (the crop's reading; the proposal is the reader's)
        version = re.search(r'name="version" value="(\d+)"', screen(env)).group(1)  # type: ignore[union-attr]
        taken = env.browser.post(
            f"/jobs/{env.job_id}/review/{fix.element_id}",
            data={
                "csrf_token": token(env.browser, f"/jobs/{env.job_id}/review"),
                "view": "split",
                "version": version,
                "action": "edit",
                "origin": WITNESS_ORIGIN,
                "latex": "a + b = d",
            },
        )
        assert taken.status_code in (200, 303)
        # The record page says the other reading was chosen (an unoffered edit would say only
        # "Edited"), and the outcome is the crop's.
        assert record.WITNESS_WORDS in fetch(client, f"/jobs/{env.job_id}/record").text
        with session_scope(env.ctx.factory) as session:
            outcomes = [
                e.outcome
                for e in session.scalars(select(Event)).all()
                if e.name == "decision_outcome"
            ]
        assert outcomes == ["replaced_crop"]

"""Upload, My documents, the job page in each state, downloads, retention wording (ux2-lane-a):
the second round of the independent reviews. Each test is one finding: what the page says, in
which order, and what it keeps."""

from __future__ import annotations

import re

import pytest

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    fake_output,
    job_id_from,
    login,
    make_pdf,
    upload,
)


def flat(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        yield env


def finish(env: WebEnv, *, filename: str = "notes.pdf", title: str | None = "Kinematics") -> str:
    output = fake_output()
    output.result.title = title
    env.converter.output = output
    job_id = job_id_from(upload(env.browser, make_pdf(1), filename=filename))
    assert env.run_worker() == job_id
    return job_id


# --------------------------------------------------------------------------- deleted, expired


def test_a_document_that_is_not_yours_to_open_gets_neutral_help_that_does_not_say_which_case(web):
    job_id = finish(web)
    bob = web.client()
    login(bob, BOB)
    page = flat(bob.get(f"/jobs/{job_id}").text)
    missing = flat(bob.get("/jobs/" + "0" * 32).text)
    assert "that this account can open" in page and "Check the address and your account" in page
    assert "ask the sender" in page
    # identical for a document that never existed
    assert page == missing or page.replace(job_id, "") == missing

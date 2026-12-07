"""Review screen at document scale: grouping and order, stable numbering, where the
reviewer lands after a decision, and that there is no bulk accept.

Uses `rich_output()` from test_web_review.py: three pages with every status in every
group, stored in scrambled order.
"""

from __future__ import annotations

import pytest

from fixtures.web.support import ALICE, WebEnv, job_id_from, login, make_pdf, token
from fixtures.web.support import upload as upload_pdf
from test_web_review import install_fake_pipeline, rich_output


@pytest.fixture
def rich(tmp_path, monkeypatch):
    fake = install_fake_pipeline(monkeypatch)
    env = WebEnv(tmp_path)
    env.converter.output = rich_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.pipeline = fake
        env.job_id = job_id_from(upload_pdf(client, make_pdf(3)))
        env.run_worker()
        yield env


def post(env, target: str, **fields):
    data = {"csrf_token": token(env.browser, f"/jobs/{env.job_id}/review"), "view": "list"} | fields
    return env.browser.post(f"/jobs/{env.job_id}/review/{target}", data=data)


def group(page: str, slug: str) -> str:
    start = page.index(f'<section id="group-{slug}"')
    return page[start : page.index("</section>", start)]


# --------------------------------------------------------------------------- no bulk accept


def test_a_bulk_post_needs_the_csrf_token_first(rich):
    response = rich.browser.post(
        f"/jobs/{rich.job_id}/review/headings",
        data={"csrf_token": "forged", "action": "accept_all"},
    )
    assert response.status_code == 403

"""T3-9: the sample document, a recorded conversion to practise on before risking a real file.

It is made from the recorded result and the source PDF under web/demo/, with no model call
for anyone, no pages, no spend, no place taken from the caps, and nothing in the usage
numbers; everything else about it is an ordinary finished document of its owner.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    login,
    make_pdf,
    token,
    upload,
)
from readablestem.web.db import (
    LARGE_COLUMNS,
    Job,
    QuotaDay,
    SpendDay,
    session_scope,
    utcnow,
)


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path, per_user_daily_page_quota=20, max_pages_per_job=30, max_upload_mb=5)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.alice = client
        env.bob = env.client()
        login(env.bob, BOB)
        yield env
        env.bob.close()


def open_sample(client) -> str:
    response = client.post("/sample", data={"csrf_token": token(client)})
    assert response.status_code == 303, response.text[:300]
    return response.headers["location"].rsplit("/", 1)[-1]


def table_count(env, model) -> int:
    with session_scope(env.ctx.factory) as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def get_job(env, job_id: str) -> Job:
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, job_id, options=LARGE_COLUMNS)
        assert job is not None
        session.expunge(job)
        return job


def test_opening_it_twice_gives_the_same_document_and_each_person_has_their_own(web):
    first = open_sample(web.alice)
    assert open_sample(web.alice) == first
    other = open_sample(web.bob)
    assert other != first
    assert table_count(web, Job) == 2
    # Nobody else can open yours.
    assert web.bob.get(f"/jobs/{first}").status_code == 404
    assert web.bob.get(f"/jobs/{first}/review").status_code == 404


def test_it_uses_no_pages_no_spend_and_takes_no_place_from_the_caps(web):
    from readablestem.web.intake import live_job_count

    # The day's pages are used up, and the day's spend too: the sample still opens.
    web.settings.per_user_daily_page_quota = 1
    upload(web.alice, make_pdf(1))
    assert table_count(web, QuotaDay) == 1
    pages_before = table_count(web, QuotaDay)
    with session_scope(web.ctx.factory) as session:
        session.merge(
            SpendDay(day=utcnow().date(), spent_usd=web.settings.daily_spend_cap_usd, held_usd=0.0)
        )
    job_id = open_sample(web.alice)
    assert get_job(web, job_id).is_sample
    with session_scope(web.ctx.factory) as session:
        used = session.scalar(select(func.sum(QuotaDay.pages)))
        spent = session.scalar(select(func.sum(SpendDay.spent_usd)))
    assert used == 1 and spent == web.settings.daily_spend_cap_usd
    assert table_count(web, QuotaDay) == pages_before
    # It is not one of the documents waiting or kept.
    with session_scope(web.ctx.factory) as session:
        user_id = session.scalar(select(Job.user_id).where(Job.id == job_id))
        assert live_job_count(session, user_id, utcnow()) == 1  # only the uploaded file


def test_opening_it_needs_the_token_and_a_signed_in_person(web):
    assert web.alice.post("/sample", data={"csrf_token": "forged"}).status_code == 403
    assert web.alice.post("/sample").status_code == 403
    anonymous = web.client()
    try:
        assert anonymous.post("/sample", data={"csrf_token": "x"}).status_code in {303, 401, 403}
    finally:
        anonymous.close()
    assert table_count(web, Job) == 0

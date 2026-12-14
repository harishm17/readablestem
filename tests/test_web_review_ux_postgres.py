"""The stale-tab guard on Postgres and on SQLite (UX review MF12, docs/web.md "Stale tabs").

Two tabs drawn at the same review version that decide at the same moment must not both
be applied: the job row is locked first (`job_access(lock=True)`, SELECT ... FOR UPDATE on
Postgres, a write transaction from the first statement on SQLite, `db.make_engine`), so the
version check and the count (`web.review.bump_result_version`) are one step. One decision is
applied, the same decision from the other tabs is answered "Already saved", every other one is
refused with a 409, and the version counts one write. Two different items decided at the same
moment are both kept.

The Postgres case runs with: uv run pytest -m postgres tests/test_web_review_ux_postgres.py
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import func, select

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload
from readablestem.web.db import ReviewEdit, session_scope
from test_web_postgres import pg_url as pg_url  # fixture, re-exported for pytest
from test_web_postgres import server_url as server_url  # fixture, re-exported for pytest

THREADS = 8


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def database(request) -> str | None:
    """None: the test environment's SQLite file; else a fresh Postgres database."""
    return None if request.param == "sqlite" else request.getfixturevalue("pg_url")


def test_decisions_sent_at_once_from_one_page_are_applied_once(database, tmp_path):
    overrides = {"database_url": database} if database else {}
    env = WebEnv(tmp_path, **overrides)
    env.converter.output = review_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        csrf = token(client, f"/jobs/{job_id}/review")
        cookies = dict(client.cookies)
        codes: list[int] = []
        errors: list[BaseException] = []

        def at_once(sends: list[tuple[str, str, str]]) -> None:
            """Each (item, action, version) from its own tab, all at the same moment."""
            start = threading.Barrier(len(sends))

            def decide(item: str, action: str, version: str) -> None:
                try:
                    tab = env.client()
                    tab.cookies.update(cookies)
                    start.wait(timeout=30)
                    response = tab.post(
                        f"/jobs/{job_id}/review/{item}",
                        data={
                            "csrf_token": csrf,
                            "action": action,
                            "version": version,
                            "acknowledge": "on",
                        },
                    )
                    codes.append(response.status_code)
                except BaseException as exc:  # reported below, with the thread's error
                    errors.append(exc)

            threads = [threading.Thread(target=decide, args=send) for send in sends]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
            assert not errors, errors

        at_once([("p1-e6", "accept" if i % 2 else "reject", "0") for i in range(THREADS)])
        # The winner's action from the other tabs is already the item's decision: "Already
        # saved" (303, nothing written, SW43); the other action is refused.
        assert sorted(codes) == [303] * (THREADS // 2) + [409] * (THREADS // 2), codes
        assert env.job(job_id).result_version == 1
        with session_scope(env.ctx.factory) as session:
            assert session.scalar(select(func.count()).select_from(ReviewEdit)) == 1

        # Two other items from two tabs drawn at the same version: both decisions are kept.
        codes.clear()
        at_once([("p1-e2", "accept", "1"), ("p1-e3", "accept", "1")])
        assert codes == [303, 303], codes
        job = env.job(job_id)
        assert job.result_version == 3
        status = {f["element_id"]: f["status"] for f in job.result_json["fixes"]}
        assert status["p1-e2"] == status["p1-e3"] == "accepted", status

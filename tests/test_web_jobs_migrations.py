"""Migrations of the jobs work (T3-1, T3-2, T3-3, T3-4, T3-9, PF5) and of the request tokens
(SW43): each follows the one before it, keeps existing jobs, lets an older release insert
rows without the new columns (a traffic rollback), downgrades and upgrades again, and
matches web/db.py.

(The Postgres variant is in test_web_postgres.py.)
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, inspect, text

from test_web_migrations import INSERT_JOB, INSERT_USER, migrate, schema_changes, upgrade

STALE = "c4a7e9b05d18"
REVISED = "e2b6d1f84a30"
REVISED_COLUMNS = {"revises_job_id", "carried_json"}
RETRY = "f7a3c9d20b15"
RETRY_COLUMNS = {"retries", "attempts_at_retry"}
PARTS = "a8c4e0b61d97"
PARTS_COLUMNS = {"part_group", "part_label"}
SAMPLE = "b1d5f7a29c46"
SAMPLE_COLUMNS = {"is_sample"}
HTML_VERSION = "7b1d3e9a4c28"
HTML_VERSION_COLUMNS = {"html_version"}
OUTCOMES = "c2f4a8d61e57"
REQUEST_TOKENS = "8b3d5f0e2a71"  # SW43: one row per submitted form
STEP_FACTS = "8b1d5f3a9e04"
STATE_FACTS = "e4b8c2d6a193"
GIVEN_BACK = "a6e2c8d4f013"  # O-493: how many times a stopped worker gave a job back
COURSE_GRANTS = "d3a8f1c5e692"
OUTPUT_VERSION = "a9c3e5b7d1f2"  # WS20.1: a count and a time of the changes to an output
GOOGLE_ADDRESS = "d2b6e8a41c57"
QUEUED_AT = "f3c9a1d7e624"  # when a job was last queued, and the file before a new run
QUEUED_AT_COLUMNS = {"queued_at", "before_run", "unfinished_code", "unfinished_at"}
DROP_LOGIN_LINKS = "c6f1b3d8e047"

# (revision, the one before it, columns it adds to jobs, tables it adds)
CHAIN = [
    (REVISED, STALE, REVISED_COLUMNS, set()),
    (RETRY, REVISED, RETRY_COLUMNS, {"step_records"}),
    (PARTS, RETRY, PARTS_COLUMNS, {"pending_uploads"}),
    (SAMPLE, PARTS, SAMPLE_COLUMNS, set()),
    (STEP_FACTS, OUTCOMES, set(), {"job_calls", "job_stages", "job_not_finished"}),
    (HTML_VERSION, STEP_FACTS, HTML_VERSION_COLUMNS, set()),
    (REQUEST_TOKENS, HTML_VERSION, set(), {"request_tokens"}),
    (OUTPUT_VERSION, STATE_FACTS, {"output_version", "output_changed_at"}, set()),
    (COURSE_GRANTS, "c5d9e1a3b7f4", set(), {"course_grants"}),  # WS27.1
    (GIVEN_BACK, COURSE_GRANTS, {"given_back"}, set()),
    (QUEUED_AT, GOOGLE_ADDRESS, QUEUED_AT_COLUMNS, set()),
]


def columns(engine, table: str = "jobs") -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(table)}


@pytest.mark.parametrize(("revision", "before", "added", "tables"), CHAIN[-2:])
def test_each_migration_keeps_jobs_and_old_inserts_still_work(
    tmp_path, revision, before, added, tables
):
    url = f"sqlite:///{tmp_path}/{revision}.db"
    migrate(url, before)
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(INSERT_USER))
            conn.execute(text(INSERT_JOB), {"id": "j1"})
    finally:
        engine.dispose()
    migrate(url, revision)
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(INSERT_JOB), {"id": "j2"})  # a release from before the columns
            found = conn.execute(text("SELECT id FROM jobs ORDER BY id")).all()
        assert [row[0] for row in found] == ["j1", "j2"]
        assert columns(engine) >= added
        assert tables <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


@pytest.mark.parametrize(("revision", "before", "added", "tables"), CHAIN[-2:])
def test_each_migration_downgrades_and_upgrades_again(tmp_path, revision, before, added, tables):
    url = f"sqlite:///{tmp_path}/down-{revision}.db"
    upgrade(url)
    migrate(url, before, down=True)
    engine = create_engine(url)
    try:
        assert not columns(engine) & added
        assert not tables & set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    upgrade(url)
    engine = create_engine(url)
    try:
        assert columns(engine) >= added
        assert schema_changes(engine) == []
    finally:
        engine.dispose()


def test_dropping_the_old_links_keeps_the_documents_and_the_downgrade_makes_the_tables(tmp_path):
    """The class links and the emailed sign-in links go with rows in them, and the account and its
    document stay; the downgrade makes the same tables again, empty."""
    url = f"sqlite:///{tmp_path}/job-links.db"
    migrate(url, QUEUED_AT)
    engine = create_engine(url)
    try:
        gone = ("job_links", "login_links")
        before = [columns(engine, table) for table in gone]
        with engine.begin() as conn:
            conn.execute(text(INSERT_USER))
            conn.execute(text(INSERT_JOB), {"id": "j1"})
            conn.execute(
                text(
                    "INSERT INTO job_links (id, job_id, token_hash, closes_at, created_at) VALUES "
                    "('l1', 'j1', 'h', '2026-12-01 00:00:00', '2026-11-20 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO login_links (id, user_id, token_hash, created_at, expires_at) "
                    "SELECT 's1', id, 'h', '2026-11-20 00:00:00', '2026-11-20 00:15:00' FROM users"
                )
            )
        migrate(url, DROP_LOGIN_LINKS)
        assert not set(gone) & set(inspect(engine).get_table_names())
        migrate(url, QUEUED_AT, down=True)
        assert [columns(engine, table) for table in gone] == before
        with engine.connect() as conn:
            for table in gone:
                assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
            assert conn.scalar(text("SELECT count(*) FROM jobs")) == 1
    finally:
        engine.dispose()


def test_a_database_at_a_released_head_gets_every_later_migration(tmp_path):
    """`STEP_FACTS` was the head of the release of 2026-11-18. A migration written later is
    put after it: one placed under it is skipped by a database already stamped there, which
    then reports itself current with a column and a table missing."""
    url = f"sqlite:///{tmp_path}/released.db"
    migrate(url, STEP_FACTS)
    engine = create_engine(url)
    try:
        assert not columns(engine) & HTML_VERSION_COLUMNS
        assert "request_tokens" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()
    upgrade(url)
    engine = create_engine(url)
    try:
        assert columns(engine) >= HTML_VERSION_COLUMNS
        assert "request_tokens" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_downgrading_the_sample_migration_deletes_sample_documents_and_keeps_the_rest(tmp_path):
    """An older release would count a sample document as the person's own file (their cap,
    the beta's numbers): the downgrade deletes it with what hangs off it."""
    url = f"sqlite:///{tmp_path}/sample-down.db"
    upgrade(url)
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(INSERT_USER))
            conn.execute(text(INSERT_JOB), {"id": "real"})
            conn.execute(text(INSERT_JOB), {"id": "sample"})
            conn.execute(text("UPDATE jobs SET is_sample = 1 WHERE id = 'sample'"))
            for job in ("real", "sample"):
                conn.execute(
                    text(
                        "INSERT INTO blobs "
                        "(id, job_id, kind, media_type, content, created_at) "
                        "VALUES (:id, :job, 'upload', 'application/pdf', x'25', "
                        "'2026-10-09 00:00:00')"
                    ),
                    {"id": f"b-{job}", "job": job},
                )
                conn.execute(
                    text(
                        "INSERT INTO review_edits "
                        "(id, job_id, user_id, element_id, action, created_at) "
                        "VALUES (:id, :job, 'u1', 'e1', 'accept', '2026-10-09 00:00:00')"
                    ),
                    {"id": f"r-{job}", "job": job},
                )
    finally:
        engine.dispose()
    migrate(url, PARTS, down=True)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            assert [r[0] for r in conn.execute(text("SELECT id FROM jobs"))] == ["real"]
            assert [r[0] for r in conn.execute(text("SELECT job_id FROM blobs"))] == ["real"]
            assert [r[0] for r in conn.execute(text("SELECT job_id FROM review_edits"))] == ["real"]
        assert "is_sample" not in columns(engine)
    finally:
        engine.dispose()


def test_jobs_from_before_the_output_version_get_version_1_and_the_time_of_their_last_change(
    tmp_path,
):
    """WS20.1: the time is the last decision, else the finish, else the upload."""
    url = f"sqlite:///{tmp_path}/output-version.db"
    migrate(url, STATE_FACTS)
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(INSERT_USER))
            for job in ("decided", "finished", "uploaded"):
                conn.execute(text(INSERT_JOB), {"id": job})
            conn.execute(
                text("UPDATE jobs SET finished_at = '2026-10-09 01:00:00' WHERE id <> 'uploaded'")
            )
            conn.execute(
                text(
                    "INSERT INTO review_edits "
                    "(id, job_id, user_id, element_id, action, created_at) "
                    "VALUES ('r1', 'decided', 'u1', 'e1', 'accept', '2026-10-09 05:00:00'), "
                    "('r2', 'decided', 'u1', 'e2', 'accept', '2026-10-09 03:00:00')"
                )
            )
    finally:
        engine.dispose()
    migrate(url, OUTPUT_VERSION)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT id, output_version, output_changed_at FROM jobs ORDER BY id")
            ).all()
        found = {row[0]: (row[1], str(row[2])[:19]) for row in rows}
        assert found == {
            "decided": (1, "2026-10-09 05:00:00"),
            "finished": (1, "2026-10-09 01:00:00"),
            "uploaded": (1, "2026-10-09 00:00:00"),
        }
    finally:
        engine.dispose()


def test_waiting_jobs_keep_the_wait_they_had_when_the_queued_time_is_added(tmp_path):
    """From the last start, else the upload, as the queue alarm measured it until then."""
    url = f"sqlite:///{tmp_path}/queued-at.db"
    migrate(url, GOOGLE_ADDRESS)
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(INSERT_USER))
            for job in ("finished", "started", "uploaded"):
                conn.execute(text(INSERT_JOB), {"id": job})
            conn.execute(text("UPDATE jobs SET status = 'queued' WHERE id <> 'finished'"))
            conn.execute(
                text("UPDATE jobs SET started_at = '2026-10-09 01:00:00' WHERE id <> 'uploaded'")
            )
        migrate(url, QUEUED_AT)
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT id, queued_at FROM jobs")).all()
        assert {row[0]: row[1] and str(row[1])[:19] for row in rows} == {
            "finished": None,
            "started": "2026-10-09 01:00:00",
            "uploaded": "2026-10-09 00:00:00",
        }
    finally:
        engine.dispose()

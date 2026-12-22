"""jobs: when a job was last queued, and what a finished one goes back to

`jobs.queued_at`: the job's last move into the queue (upload, "Try again", a re-run, a stopped
worker's job put back). The queue alarm (`web.health.queue_numbers`) measures a wait from it.
Jobs waiting now take what the alarm measured from before, their last start or their upload;
others stay NULL until they are next queued.

`jobs.before_run`, `jobs.unfinished_code`, `jobs.unfinished_at`: a finished document that is
converted again and whose new run ends without a result is finished again as it was
(`web.retry.stop`), with the reason and the time of that end for its notice. NULL for every
existing job. Additive; the downgrade drops the columns.

Revision ID: f3c9a1d7e624
Revises: d2b6e8a41c57
Create Date: 2026-12-22 12:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3c9a1d7e624"
down_revision: str | Sequence[str] | None = "d2b6e8a41c57"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("before_run", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("unfinished_code", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("unfinished_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE jobs SET queued_at = COALESCE(started_at, created_at) WHERE status = 'queued'"
    )


def downgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.drop_column("unfinished_at")
        batch_op.drop_column("unfinished_code")
        batch_op.drop_column("before_run")
        batch_op.drop_column("queued_at")

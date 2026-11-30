"""jobs given back: how many times a stopping worker handed a job back

`jobs.given_back`: how many times, since the last "Try again", a worker that was stopped (a
deploy) ended a running job's lease and gave the attempt back (`web.worker.Worker.stop`). A
queued job with a count above 0 was started and put back, so its page says it is starting
again, as for a lost attempt. The count is capped (`GIVE_BACKS_PER_TRY`): after that a stop
counts as a lost attempt. Additive; existing rows get 0; the downgrade drops the column.

Revision ID: a6e2c8d4f013
Revises: d3a8f1c5e692
Create Date: 2026-11-29 09:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a6e2c8d4f013"
down_revision: str | Sequence[str] | None = "d3a8f1c5e692"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("given_back", sa.Integer(), server_default="0", nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.drop_column("given_back")

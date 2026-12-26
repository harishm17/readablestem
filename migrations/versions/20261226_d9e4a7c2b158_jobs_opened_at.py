"""add jobs.opened_at, when somebody first opened the converted file

A finished document says "Converted, not checked yet" until somebody who can review it has opened
the review, the preview or the listening page (`web.states`). NULL: nobody has. A finished document
with a recorded decision was opened: it gets the time of the last one. Another one finished before
this release says that nobody opened it until somebody does.

Revision ID: d9e4a7c2b158
Revises: c6f1b3d8e047
Create Date: 2026-12-26 08:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d9e4a7c2b158"
down_revision: str | Sequence[str] | None = "c6f1b3d8e047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE jobs SET opened_at = (SELECT max(created_at) FROM review_edits"
        " WHERE review_edits.job_id = jobs.id AND review_edits.action != 'carried')"
        " WHERE status = 'done'"
    )


def downgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.drop_column("opened_at")

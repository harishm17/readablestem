"""drop job_links, the table of the deleted class links

`job_links` held the class links to a published student version, switched off since they were
built. 0.5.36 deleted their code, so neither it nor 0.5.37 opens the table and a roll-back still
works. A row, if there were one, is a link's label, its dates and how often it was opened: no
address and no document, and the link itself has answered 404 since 0.5.36.

`login_links` (the emailed sign-in link, deleted in this release) stays: 0.5.37 deletes from it
when an account is deleted. The next release drops it
(`web.database.TABLES_WITHOUT_A_MODEL`).

The downgrade makes the table again, empty, as `b7d2f4a8c613` made it.

Revision ID: a4d8e2f6b915
Revises: f3c9a1d7e624
Create Date: 2026-12-23 12:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4d8e2f6b915"
down_revision: str | Sequence[str] | None = "f3c9a1d7e624"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("job_links", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_job_links_job_id"))
        batch_op.drop_index(batch_op.f("ix_job_links_closes_at"))
    op.drop_table("job_links")


def downgrade() -> None:
    op.create_table(
        "job_links",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("job_id", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=8), server_default="class", nullable=False),
        sa.Column("label", sa.String(length=80), server_default="", nullable=False),
        sa.Column("opens_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closes_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("open_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    with op.batch_alter_table("job_links", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_job_links_closes_at"), ["closes_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_job_links_job_id"), ["job_id"], unique=False)

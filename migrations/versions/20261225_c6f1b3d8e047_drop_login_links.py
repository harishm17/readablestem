"""drop login_links, the table of the deleted emailed sign-in links

0.5.38 deleted the code of the sign-in link sent by email, so neither it nor this release opens
the table (0.5.37 deleted from it when an account was deleted, which is why the drop waited one
release). A row is the hash of a link that worked for minutes, its account, address and dates.

The downgrade makes the table again, empty, as `5e2b8d70a3c1` and `ecb0b22515e0` made it.

Revision ID: c6f1b3d8e047
Revises: a4d8e2f6b915
Create Date: 2026-12-25 03:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c6f1b3d8e047"
down_revision: str | Sequence[str] | None = "a4d8e2f6b915"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("login_links", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_login_links_user_id"))
        batch_op.drop_index(batch_op.f("ix_login_links_expires_at"))
    op.drop_table("login_links")


def downgrade() -> None:
    op.create_table(
        "login_links",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    with op.batch_alter_table("login_links", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_login_links_expires_at"), ["expires_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_login_links_user_id"), ["user_id"], unique=False)

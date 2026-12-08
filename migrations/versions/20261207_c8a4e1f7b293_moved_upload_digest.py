"""blobs: the digest of an upload's moved bytes

`blobs.moved_sha256`: the SHA-256 (hex) of an upload's bytes where the server stored what
`structure_move.move` wrote (`web.intake.store_job`). A child that opens the stored bytes skips
the move only when the stored bytes still have this digest (`web.db.upload_of`). Additive and
nullable: uploads stored before this have none and are moved by every child that opens them, as
before; the downgrade drops the column.

Revision ID: c8a4e1f7b293
Revises: b7f3d9a2e418
Create Date: 2026-12-07 09:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8a4e1f7b293"
down_revision: str | Sequence[str] | None = "b7f3d9a2e418"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("blobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("moved_sha256", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("blobs", schema=None) as batch_op:
        batch_op.drop_column("moved_sha256")

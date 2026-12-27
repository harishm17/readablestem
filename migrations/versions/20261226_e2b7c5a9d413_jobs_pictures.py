"""add jobs.pictures, which crop each picture in the stored file was made from

Hashes only (`pipeline.figure_images.recorded`): making a file again takes the pictures that did
not change from the file before it instead of encoding them again. NULL on every row from before:
their pictures are encoded once more, the next time their file is made.

Revision ID: e2b7c5a9d413
Revises: d9e4a7c2b158
Create Date: 2026-12-26 12:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2b7c5a9d413"
down_revision: str | Sequence[str] | None = "d9e4a7c2b158"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("pictures", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.drop_column("pictures")

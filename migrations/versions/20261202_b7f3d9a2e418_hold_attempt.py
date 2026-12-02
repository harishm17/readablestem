"""spend holds: which attempt of a job made the hold

`spend_holds.attempt`: the attempt number of the claim that made the hold. A release by job
(`web.spend.DbSpendGuard.release_holds`) now gives back only the named attempt's holds, so the
cleanup of an attempt that overran its lease cannot release the holds of the attempt that took
the job over. Additive and nullable: holds that exist when this runs have none and are released
by age, as before; the downgrade drops the column.

Revision ID: b7f3d9a2e418
Revises: a6e2c8d4f013
Create Date: 2026-12-02 09:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7f3d9a2e418"
down_revision: str | Sequence[str] | None = "a6e2c8d4f013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("spend_holds", schema=None) as batch_op:
        batch_op.add_column(sa.Column("attempt", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("spend_holds", schema=None) as batch_op:
        batch_op.drop_column("attempt")

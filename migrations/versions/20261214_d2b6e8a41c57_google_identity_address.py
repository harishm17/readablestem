"""auth_identities: the address a Google identity signs in with

`auth_identities.email`: for a Google identity, the verified address it signed in with
(the user's own address or one an admin linked to them). Once an address has a Google
identity, a Google sign-in with that address and another `sub` is refused
(`web.identities.claim_google`), so a re-created or reassigned Google account on the same
address no longer signs in to the account.

Existing Google rows of a user with no linked addresses can only have come from the user's
own address, so they take it. Rows of a user with linked addresses are left empty: which
address they came from is not known. The next sign-in with the same `sub` fills the row in.
While a user has such a row, a Google sign-in with any other `sub` is refused on every
address of theirs; an admin who removes one of the user's linked addresses clears these rows.
Microsoft rows stay empty (Microsoft signs in by identity). The downgrade drops the column.

Revision ID: d2b6e8a41c57
Revises: c8a4e1f7b293
Create Date: 2026-12-14 12:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d2b6e8a41c57"
down_revision: str | Sequence[str] | None = "c8a4e1f7b293"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("auth_identities", schema=None) as batch_op:
        batch_op.add_column(sa.Column("email", sa.String(length=320), nullable=True))
    op.execute(
        "UPDATE auth_identities SET email = "
        "(SELECT users.email FROM users WHERE users.id = auth_identities.user_id) "
        "WHERE provider = 'google' "
        "AND user_id NOT IN (SELECT linked_emails.user_id FROM linked_emails)"
    )


def downgrade() -> None:
    with op.batch_alter_table("auth_identities", schema=None) as batch_op:
        batch_op.drop_column("email")

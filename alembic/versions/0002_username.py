"""Replace the users email column with username. No rows are inserted."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_username"
down_revision = "0001_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_users_email", table_name="users")
    op.alter_column(
        "users",
        "email",
        new_column_name="username",
        existing_type=sa.String(length=320),
        type_=sa.String(length=64),
        existing_nullable=False,
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_users_username", table_name="users")
    op.alter_column(
        "users",
        "username",
        new_column_name="email",
        existing_type=sa.String(length=64),
        type_=sa.String(length=320),
        existing_nullable=False,
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

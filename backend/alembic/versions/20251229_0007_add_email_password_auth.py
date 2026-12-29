"""add password_hash column to users for email/password authentication

Revision ID: 20251229_0007
Revises: 20251229_0006
Create Date: 2026-12-29
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20251229_0007"
down_revision: Union[str, Sequence[str], None] = "20251229_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("password_hash", sa.String(length=512), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "password_hash")

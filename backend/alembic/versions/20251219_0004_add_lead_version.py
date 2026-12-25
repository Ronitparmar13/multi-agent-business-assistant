"""add optimistic locking version column to leads

Revision ID: 20251219_0004
Revises: 20251219_0003
Create Date: 2026-12-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20251219_0004"
down_revision: Union[str, Sequence[str], None] = "20251219_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("leads") as batch_op:
        batch_op.add_column(
            sa.Column(
                "version",
                sa.Integer(),
                nullable=False,
                server_default="1",
            )
        )
        batch_op.create_check_constraint(
            "ck_leads_version_positive",
            "version >= 1",
        )


def downgrade() -> None:
    with op.batch_alter_table("leads") as batch_op:
        batch_op.drop_constraint("ck_leads_version_positive", type_="check")
        batch_op.drop_column("version")

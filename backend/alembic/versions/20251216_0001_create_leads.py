"""create leads table

Revision ID: 20251216_0001
Revises:
Create Date: 2025-12-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20251216_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEAD_STATUS_CHECK_SQL = (
    "status IN ('new', 'qualified', 'contacted', 'converted', 'lost', 'disqualified')"
)


def upgrade() -> None:
    op.create_table(
        "leads",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("contact_name", sa.String(length=255), nullable=True),
        sa.Column("contact_email", sa.String(length=255), nullable=True),
        sa.Column("contact_phone", sa.String(length=64), nullable=True),
        sa.Column("company", sa.String(length=255), nullable=True),
        sa.Column("interest", sa.Text(), nullable=True),
        sa.Column("budget", sa.String(length=128), nullable=True),
        sa.Column("timeline", sa.String(length=128), nullable=True),
        sa.Column("lead_score", sa.Float(), nullable=True),
        sa.Column("scoring_breakdown", sa.JSON(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="new",
        ),
        sa.Column("source", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(LEAD_STATUS_CHECK_SQL, name="ck_leads_status_valid"),
    )
    op.create_index("ix_leads_workspace_id", "leads", ["workspace_id"])
    op.create_index(
        "ix_leads_workspace_email",
        "leads",
        ["workspace_id", "contact_email"],
    )
    op.create_index(
        "ix_leads_workspace_status",
        "leads",
        ["workspace_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_leads_workspace_status", table_name="leads")
    op.drop_index("ix_leads_workspace_email", table_name="leads")
    op.drop_index("ix_leads_workspace_id", table_name="leads")
    op.drop_table("leads")

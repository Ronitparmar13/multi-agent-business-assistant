"""add follow_up_drafts table and lead idempotency_key

Revision ID: 20251219_0002
Revises: 20251216_0001
Create Date: 2026-12-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20251219_0002"
down_revision: Union[str, Sequence[str], None] = "20251216_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FOLLOW_UP_DRAFT_STATUS_CHECK_SQL = (
    "status IN ('draft', 'pending_approval', 'approved', 'sent', "
    "'rejected', 'failed', 'cancelled')"
)
SENT_DELIVERY_PROOF_CHECK_SQL = (
    "status != 'sent' OR "
    "(provider_message_id IS NOT NULL AND provider_message_id != '' "
    "AND sent_at IS NOT NULL)"
)


def upgrade() -> None:
    with op.batch_alter_table("leads") as batch_op:
        batch_op.add_column(
            sa.Column("idempotency_key", sa.String(length=128), nullable=True)
        )
        batch_op.create_unique_constraint(
            "uq_leads_workspace_idempotency",
            ["workspace_id", "idempotency_key"],
        )

    op.create_table(
        "follow_up_drafts",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column(
            "lead_id",
            sa.String(length=36),
            sa.ForeignKey("leads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("recipient_email", sa.String(length=255), nullable=True),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="draft",
        ),
        sa.Column("approved_by", sa.String(length=128), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_message_id", sa.String(length=255), nullable=True),
        sa.Column("sanitized_error", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("send_idempotency_key", sa.String(length=128), nullable=True),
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
        sa.CheckConstraint(
            FOLLOW_UP_DRAFT_STATUS_CHECK_SQL,
            name="ck_follow_up_drafts_status_valid",
        ),
        sa.CheckConstraint(
            SENT_DELIVERY_PROOF_CHECK_SQL,
            name="ck_follow_up_drafts_sent_has_delivery_proof",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "idempotency_key",
            name="uq_follow_up_drafts_workspace_idempotency",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "send_idempotency_key",
            name="uq_follow_up_drafts_workspace_send_idempotency",
        ),
    )
    op.create_index(
        "ix_follow_up_drafts_workspace_id",
        "follow_up_drafts",
        ["workspace_id"],
    )
    op.create_index(
        "ix_follow_up_drafts_workspace_lead",
        "follow_up_drafts",
        ["workspace_id", "lead_id"],
    )
    op.create_index(
        "ix_follow_up_drafts_workspace_status",
        "follow_up_drafts",
        ["workspace_id", "status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_follow_up_drafts_workspace_status",
        table_name="follow_up_drafts",
    )
    op.drop_index(
        "ix_follow_up_drafts_workspace_lead",
        table_name="follow_up_drafts",
    )
    op.drop_index(
        "ix_follow_up_drafts_workspace_id",
        table_name="follow_up_drafts",
    )
    op.drop_table("follow_up_drafts")

    with op.batch_alter_table("leads") as batch_op:
        batch_op.drop_constraint("uq_leads_workspace_idempotency", type_="unique")
        batch_op.drop_column("idempotency_key")

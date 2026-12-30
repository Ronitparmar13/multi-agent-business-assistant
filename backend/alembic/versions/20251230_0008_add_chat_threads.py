"""add chat_threads table for persistent per-user conversation history

Revision ID: 20251230_0008
Revises: 20251229_0007
Create Date: 2026-12-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20251230_0008"
down_revision: Union[str, Sequence[str], None] = "20251229_0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chat_threads",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("conversation_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False, server_default="New chat"),
        sa.Column("dataset_id", sa.String(length=128), nullable=True),
        sa.Column("last_agent", sa.String(length=32), nullable=True),
        sa.Column("is_greeting", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_general_chat", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("handoff_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("entries_json", sa.JSON(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "user_id",
            "conversation_id",
            name="uq_chat_threads_owner_conv",
        ),
    )
    op.create_index(
        "ix_chat_threads_owner_updated",
        "chat_threads",
        ["workspace_id", "user_id", "updated_at_ms"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_chat_threads_owner_updated", table_name="chat_threads")
    op.drop_table("chat_threads")

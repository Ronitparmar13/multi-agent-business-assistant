"""add analytics_datasets and analytics_queries tables

Revision ID: 20251221_0005
Revises: 20251219_0004
Create Date: 2026-12-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20251221_0005"
down_revision: Union[str, Sequence[str], None] = "20251219_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "analytics_datasets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=128), nullable=False),
        sa.Column("file_type", sa.String(length=16), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("sheet_name", sa.String(length=128), nullable=True),
        sa.Column("available_sheets", sa.JSON(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("column_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("schema_json", sa.JSON(), nullable=False),
        sa.Column("profile_json", sa.JSON(), nullable=False),
        sa.Column("uploaded_by", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="ready"),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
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
            "status IN ('ready', 'deleted')",
            name="ck_analytics_datasets_status_valid",
        ),
        sa.CheckConstraint(
            "file_type IN ('csv', 'xlsx')",
            name="ck_analytics_datasets_file_type_valid",
        ),
        sa.CheckConstraint("file_size_bytes > 0", name="ck_analytics_datasets_size_pos"),
        sa.CheckConstraint("row_count >= 0", name="ck_analytics_datasets_rows_nonneg"),
        sa.CheckConstraint("column_count >= 0", name="ck_analytics_datasets_cols_nonneg"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_analytics_datasets_workspace_id",
        "analytics_datasets",
        ["workspace_id"],
    )
    op.create_index(
        "ix_analytics_datasets_workspace_status",
        "analytics_datasets",
        ["workspace_id", "status"],
    )
    op.create_index(
        "ix_analytics_datasets_workspace_created",
        "analytics_datasets",
        ["workspace_id", "created_at"],
    )

    op.create_table(
        "analytics_queries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("dataset_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("normalized_plan_json", sa.JSON(), nullable=True),
        sa.Column("cache_key", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("result_meta_json", sa.JSON(), nullable=True),
        sa.Column("result_payload_json", sa.JSON(), nullable=True),
        sa.Column("model_used", sa.String(length=128), nullable=True),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('success', 'clarification_needed', 'unsupported', 'rejected_unsafe', 'failed')",
            name="ck_analytics_queries_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["analytics_datasets.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_analytics_queries_workspace_dataset",
        "analytics_queries",
        ["workspace_id", "dataset_id"],
    )
    op.create_index(
        "ix_analytics_queries_workspace_created",
        "analytics_queries",
        ["workspace_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_analytics_queries_workspace_created", table_name="analytics_queries")
    op.drop_index("ix_analytics_queries_workspace_dataset", table_name="analytics_queries")
    op.drop_table("analytics_queries")

    op.drop_index("ix_analytics_datasets_workspace_created", table_name="analytics_datasets")
    op.drop_index("ix_analytics_datasets_workspace_status", table_name="analytics_datasets")
    op.drop_index("ix_analytics_datasets_workspace_id", table_name="analytics_datasets")
    op.drop_table("analytics_datasets")

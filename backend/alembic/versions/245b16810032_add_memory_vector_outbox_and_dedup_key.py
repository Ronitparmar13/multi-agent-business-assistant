"""add memory vector outbox and dedup key

Revision ID: 245b16810032
Revises: 4aa14a6010aa
"""

from typing import Sequence, Union
import hashlib
import json
import re

from alembic import op
import sqlalchemy as sa


revision: str = "245b16810032"
down_revision: Union[str, Sequence[str], None] = "4aa14a6010aa"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _make_dedup_key(
    workspace_id: str,
    user_id: str,
    memory_type: str,
    content: str,
) -> str:
    """Generate a deterministic, owner-scoped memory fingerprint."""
    normalized_content = re.sub(
        r"\s+",
        " ",
        content.strip(),
    ).casefold()

    identity = json.dumps(
        [
            workspace_id,
            user_id,
            memory_type,
            normalized_content,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )

    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def upgrade() -> None:
    op.create_table(
        "memory_vector_outbox",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("memory_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("operation", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="pending",
            nullable=False,
        ),
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("last_error", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "operation IN ('upsert', 'delete')",
            name="ck_memory_vector_outbox_operation_valid",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processed')",
            name="ck_memory_vector_outbox_status_valid",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name="ck_memory_vector_outbox_attempts_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    with op.batch_alter_table(
        "memory_vector_outbox",
        schema=None,
    ) as batch_op:
        batch_op.create_index(
            "ix_memory_vector_outbox_memory_id",
            ["memory_id"],
            unique=False,
        )
        batch_op.create_index(
            "ix_memory_vector_outbox_owner_status_created",
            ["workspace_id", "user_id", "status", "created_at"],
            unique=False,
        )

    # Add the nullable field and its unique constraint.
    # Multiple NULL values are allowed for existing inactive records.
    with op.batch_alter_table(
        "memory_records",
        schema=None,
    ) as batch_op:
        batch_op.add_column(
            sa.Column("dedup_key", sa.String(length=64), nullable=True)
        )
        batch_op.create_unique_constraint(
            "uq_memory_records_owner_dedup_key",
            ["workspace_id", "user_id", "dedup_key"],
        )

    # Backfill active records without deleting existing memories.
    connection = op.get_bind()

    rows = connection.execute(
        sa.text(
            """
            SELECT id, workspace_id, user_id, memory_type, content
            FROM memory_records
            WHERE is_active = 1
            ORDER BY created_at ASC, id ASC
            """
        )
    ).mappings().all()

    seen_keys: set[tuple[str, str, str]] = set()

    for row in rows:
        base_key = _make_dedup_key(
            row["workspace_id"],
            row["user_id"],
            row["memory_type"],
            row["content"],
        )

        scope_key = (
            row["workspace_id"],
            row["user_id"],
            base_key,
        )

        if scope_key not in seen_keys:
            dedup_key = base_key
            seen_keys.add(scope_key)
        else:
            # Preserve historical duplicates while reserving the
            # canonical fingerprint for future duplicate detection.
            dedup_key = hashlib.sha256(
                f"{base_key}:legacy-duplicate:{row['id']}".encode("utf-8")
            ).hexdigest()

        connection.execute(
            sa.text(
                """
                UPDATE memory_records
                SET dedup_key = :dedup_key
                WHERE id = :memory_id
                """
            ),
            {
                "dedup_key": dedup_key,
                "memory_id": row["id"],
            },
        )


def downgrade() -> None:
    with op.batch_alter_table(
        "memory_records",
        schema=None,
    ) as batch_op:
        batch_op.drop_constraint(
            "uq_memory_records_owner_dedup_key",
            type_="unique",
        )
        batch_op.drop_column("dedup_key")

    with op.batch_alter_table(
        "memory_vector_outbox",
        schema=None,
    ) as batch_op:
        batch_op.drop_index("ix_memory_vector_outbox_owner_status_created")
        batch_op.drop_index("ix_memory_vector_outbox_memory_id")

    op.drop_table("memory_vector_outbox")
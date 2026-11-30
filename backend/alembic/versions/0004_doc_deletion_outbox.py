"""Create durable document_deletion_outbox table for retryable object cleanup.

Revision ID: 0004_doc_deletion_outbox
Revises: 0003_doc_failed_scan_status
Create Date: 2026-11-30 00:00:00+00:00

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0004_doc_deletion_outbox"
down_revision: str | Sequence[str] | None = "0003_doc_failed_scan_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_deletion_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("reason", sa.String(length=40), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "max_attempts",
            sa.Integer(),
            server_default=sa.text("5"),
            nullable=False,
        ),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("last_error_category", sa.String(length=64), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_document_deletion_outbox_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_document_deletion_outbox_workspace_id_workspaces"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_document_deletion_outbox_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_deletion_outbox")),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'SUCCEEDED', 'FAILED')",
            name=op.f("ck_document_deletion_outbox_status_valid"),
        ),
        sa.CheckConstraint(
            "reason IN ('INFECTED_QUARANTINE_PURGE', 'UPLOAD_ROLLBACK_CLEANUP', 'ORPHAN_CLEANUP', 'DOCUMENT_DELETE')",
            name=op.f("ck_document_deletion_outbox_reason_valid"),
        ),
        sa.CheckConstraint(
            "attempts >= 0 AND max_attempts >= 1",
            name=op.f("ck_document_deletion_outbox_attempts_bounds"),
        ),
    )
    op.create_index(
        "ix_doc_del_outbox_status_next",
        "document_deletion_outbox",
        ["status", "next_attempt_at"],
        unique=False,
    )
    op.create_index(
        "ix_doc_del_outbox_ws_status",
        "document_deletion_outbox",
        ["workspace_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_doc_del_outbox_active_key",
        "document_deletion_outbox",
        ["storage_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'PROCESSING')"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_doc_del_outbox_active_key",
        table_name="document_deletion_outbox",
    )
    op.drop_index(
        "ix_doc_del_outbox_ws_status",
        table_name="document_deletion_outbox",
    )
    op.drop_index(
        "ix_doc_del_outbox_status_next",
        table_name="document_deletion_outbox",
    )
    op.drop_table("document_deletion_outbox")

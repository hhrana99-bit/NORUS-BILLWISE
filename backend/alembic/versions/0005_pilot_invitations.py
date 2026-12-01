"""Add pilot_invitations table for single-use pilot onboarding gate.

Revision ID: 0005_pilot_invitations
Revises: 0004_doc_deletion_outbox
Create Date: 2026-12-01 00:00:00+00:00

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0005_pilot_invitations"
down_revision: str | Sequence[str] | None = "0004_doc_deletion_outbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pilot_invitations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invited_email", sa.String(length=255), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("allowed_organization_name", sa.String(length=200), nullable=True),
        sa.Column("issued_by", sa.String(length=160), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "invited_email = lower(trim(invited_email))",
            name=op.f("ck_pilot_invitations_pilot_invite_email_lower"),
        ),
        sa.CheckConstraint(
            "char_length(trim(invited_email)) > 0",
            name=op.f("ck_pilot_invitations_pilot_invite_email_non_empty"),
        ),
        sa.CheckConstraint(
            "char_length(trim(issued_by)) > 0",
            name=op.f("ck_pilot_invitations_pilot_invite_issued_by_non_empty"),
        ),
        sa.CheckConstraint(
            "NOT (used_at IS NOT NULL AND revoked_at IS NOT NULL)",
            name=op.f("ck_pilot_invitations_pilot_invite_used_or_revoked"),
        ),
        sa.ForeignKeyConstraint(
            ["used_by_user_id"],
            ["users.id"],
            name="fk_pilot_invitations_used_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_pilot_invitations"),
        sa.UniqueConstraint("token_hash", name="uq_pilot_invitations_token_hash"),
    )
    op.create_index(
        "ix_pilot_invitations_email",
        "pilot_invitations",
        ["invited_email"],
        unique=False,
    )
    op.create_index(
        "ix_pilot_invitations_expires_at",
        "pilot_invitations",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_pilot_invitations_expires_at", table_name="pilot_invitations")
    op.drop_index("ix_pilot_invitations_email", table_name="pilot_invitations")
    op.drop_table("pilot_invitations")

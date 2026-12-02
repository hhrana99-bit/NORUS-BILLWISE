from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.tenancy import PilotInvitation, utc_now
from app.schemas.auth import normalize_and_validate_email

logger = logging.getLogger(__name__)

PilotInviteStatus = Literal["ACTIVE", "USED", "REVOKED", "EXPIRED"]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def generate_pilot_invite_token() -> str:
    """Generate a high-entropy single-use pilot invitation token."""
    return f"nbw_pilot_{secrets.token_urlsafe(32)}"


def hash_pilot_invite_token(raw_token: str) -> str:
    """Hash a pilot invitation token with SHA-256 (plaintext tokens are never persisted)."""
    cleaned = raw_token.strip()
    if not cleaned:
        raise ValueError("Pilot invitation token cannot be blank.")
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def derive_pilot_invite_status(
    invite: PilotInvitation,
    *,
    now: datetime | None = None,
) -> PilotInviteStatus:
    current = now or utc_now()
    if invite.revoked_at is not None:
        return "REVOKED"
    if invite.used_at is not None:
        return "USED"
    if _ensure_utc(invite.expires_at) <= current:
        return "EXPIRED"
    return "ACTIVE"


def create_pilot_invitation(
    db: Session,
    *,
    invited_email: str,
    issued_by: str,
    allowed_organization_name: str | None = None,
    note: str | None = None,
    expires_hours: int = 72,
) -> tuple[PilotInvitation, str]:
    """Create a SHA-256 hashed, email-bound, single-use pilot invitation."""
    normalized_email = normalize_and_validate_email(invited_email)
    clean_issuer = issued_by.strip()
    if not clean_issuer or len(clean_issuer) > 160:
        raise ValueError("issued_by must be between 1 and 160 characters.")
    if not (1 <= expires_hours <= 720):
        raise ValueError("expires_hours must be between 1 and 720.")

    clean_org = allowed_organization_name.strip() if allowed_organization_name else None
    if clean_org == "":
        clean_org = None
    if clean_org is not None and len(clean_org) > 200:
        raise ValueError("allowed_organization_name must be at most 200 characters.")

    clean_note = note.strip() if note else None
    if clean_note == "":
        clean_note = None
    if clean_note is not None and len(clean_note) > 500:
        raise ValueError("note must be at most 500 characters.")

    raw_token = generate_pilot_invite_token()
    token_hash = hash_pilot_invite_token(raw_token)
    expires_at = utc_now() + timedelta(hours=expires_hours)

    invite = PilotInvitation(
        invited_email=normalized_email,
        token_hash=token_hash,
        allowed_organization_name=clean_org,
        issued_by=clean_issuer,
        note=clean_note,
        expires_at=expires_at,
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)

    logger.info(
        "Issued pilot invitation id=%s expires_hours=%d",
        invite.id,
        expires_hours,
    )
    return invite, raw_token


def list_pilot_invitations(
    db: Session,
    *,
    include_inactive: bool = False,
    limit: int = 100,
) -> list[PilotInvitation]:
    """List pilot invitations ordered newest-first (hashes and tokens are never returned)."""
    bounded_limit = min(max(int(limit), 1), 500)
    stmt = select(PilotInvitation)
    if not include_inactive:
        now = utc_now()
        stmt = stmt.where(
            PilotInvitation.used_at.is_(None),
            PilotInvitation.revoked_at.is_(None),
            PilotInvitation.expires_at > now,
        )
    stmt = stmt.order_by(PilotInvitation.created_at.desc()).limit(bounded_limit)
    return list(db.scalars(stmt))


def revoke_pilot_invitations(
    db: Session,
    *,
    invite_id: uuid.UUID | None = None,
    email: str | None = None,
) -> int:
    """Revoke active unconsumed pilot invitations by ID or invited email."""
    if invite_id is None and not email:
        raise ValueError("Either invite_id or email is required to revoke pilot invitations.")

    stmt = select(PilotInvitation).where(
        PilotInvitation.used_at.is_(None),
        PilotInvitation.revoked_at.is_(None),
    )
    if invite_id is not None:
        stmt = stmt.where(PilotInvitation.id == invite_id)
    if email is not None:
        normalized_email = normalize_and_validate_email(email)
        stmt = stmt.where(PilotInvitation.invited_email == normalized_email)

    invites = list(db.scalars(stmt.with_for_update()))
    if not invites:
        return 0

    now = utc_now()
    for invite in invites:
        invite.revoked_at = now
    db.commit()
    logger.info("Revoked %d active pilot invitation(s).", len(invites))
    return len(invites)


def lock_and_validate_pilot_invite(
    db: Session,
    *,
    raw_token: str | None,
    email: str,
    organization_name: str | None,
    required: bool,
) -> PilotInvitation | None:
    """Lock and validate a pilot invitation token within the registration transaction.

    Uses ``SELECT ... FOR UPDATE`` so concurrent registration attempts cannot
    consume the same single-use pilot token. Does not mutate ``used_at`` until
    registration records are created; caller commits or rolls back atomically.
    """
    cleaned_token = raw_token.strip() if raw_token else ""
    if not cleaned_token:
        if required:
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="PILOT_INVITE_REQUIRED",
                message="Pilot registration requires a valid invitation token.",
            )
        return None

    token_hash = hash_pilot_invite_token(cleaned_token)
    invite = db.scalar(
        select(PilotInvitation)
        .where(PilotInvitation.token_hash == token_hash)
        .with_for_update()
    )
    if invite is None:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="INVALID_PILOT_INVITE",
            message="Invalid or expired pilot invitation token.",
        )

    now = utc_now()
    if invite.revoked_at is not None:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="INVALID_PILOT_INVITE",
            message="Pilot invitation has been revoked.",
        )
    if invite.used_at is not None:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="INVALID_PILOT_INVITE",
            message="Pilot invitation has already been used.",
        )
    if _ensure_utc(invite.expires_at) <= now:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="INVALID_PILOT_INVITE",
            message="Pilot invitation has expired.",
        )

    normalized_email = email.strip().lower()
    if invite.invited_email.strip().lower() != normalized_email:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="INVALID_PILOT_INVITE",
            message="Pilot invitation is bound to a different email address.",
        )

    allowed_org = (invite.allowed_organization_name or "").strip()
    if allowed_org:
        supplied_org = (organization_name or "").strip()
        if not supplied_org or supplied_org.lower() != allowed_org.lower():
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="INVALID_PILOT_INVITE",
                message="Pilot invitation does not match the authorized organization name.",
            )

    return invite

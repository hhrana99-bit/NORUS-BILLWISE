from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.accounting import DocumentDeletionJob
from app.models.tenancy import Workspace, utc_now
from app.services.storage_service import (
    DocumentStorage,
    StorageUnavailableError,
    validate_storage_key,
)

logger = logging.getLogger(__name__)

DeletionReason = Literal[
    "INFECTED_QUARANTINE_PURGE",
    "UPLOAD_ROLLBACK_CLEANUP",
    "ORPHAN_CLEANUP",
    "DOCUMENT_DELETE",
]
DeletionStatus = Literal["PENDING", "PROCESSING", "SUCCEEDED", "FAILED"]


@dataclass(frozen=True)
class DeletionBatchResult:
    claimed: int
    succeeded: int
    retried: int
    failed: int


@dataclass(frozen=True)
class DeletionOutboxSummary:
    pending: int
    processing: int
    succeeded: int
    failed: int
    overdue_pending: int


def classify_deletion_error(exc: Exception) -> str:
    """Map deletion exceptions to bounded, non-sensitive error categories."""
    if isinstance(exc, StorageUnavailableError):
        return exc.error_category[:64]
    if isinstance(exc, AppError):
        return exc.code.lower()[:64]
    if isinstance(exc, TimeoutError):
        return "storage_timeout"
    return "storage_delete_error"


def compute_retry_backoff_seconds(
    *,
    attempts: int,
    base_backoff_seconds: int = 30,
    max_backoff_seconds: int = 3600,
) -> int:
    """Compute bounded exponential retry delay without arithmetic overflow."""
    if attempts <= 1:
        return min(max_backoff_seconds, max(1, base_backoff_seconds))
    exponent = min(attempts - 1, 20)
    delay = base_backoff_seconds * (2**exponent)
    return min(max_backoff_seconds, max(1, delay))


def enqueue_deletion_job(
    db: Session,
    *,
    organization_id: uuid.UUID,
    workspace_id: uuid.UUID,
    storage_key: str,
    reason: DeletionReason,
    document_id: uuid.UUID | None = None,
    max_attempts: int = 5,
    initial_error_category: str | None = None,
    next_attempt_at: datetime | None = None,
) -> DocumentDeletionJob:
    """Durably enqueue a document object deletion job (idempotent for active keys)."""
    validated_key = validate_storage_key(storage_key)
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1.")

    existing = db.scalar(
        select(DocumentDeletionJob).where(
            DocumentDeletionJob.storage_key == validated_key,
            DocumentDeletionJob.status.in_(("PENDING", "PROCESSING")),
        )
    )
    if existing is not None:
        return existing

    now = utc_now()
    job = DocumentDeletionJob(
        organization_id=organization_id,
        workspace_id=workspace_id,
        document_id=document_id,
        storage_key=validated_key,
        reason=reason,
        status="PENDING",
        attempts=0,
        max_attempts=max_attempts,
        next_attempt_at=next_attempt_at or now,
        last_error_category=initial_error_category[:64] if initial_error_category else None,
        last_error_at=now if initial_error_category else None,
    )
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
        return job
    except IntegrityError:
        concurrent = db.scalar(
            select(DocumentDeletionJob).where(
                DocumentDeletionJob.storage_key == validated_key,
                DocumentDeletionJob.status.in_(("PENDING", "PROCESSING")),
            )
        )
        if concurrent is not None:
            return concurrent
        raise


def claim_due_deletion_jobs(
    db: Session,
    *,
    worker_id: str,
    limit: int = 50,
    lease_seconds: int = 300,
    now: datetime | None = None,
) -> list[DocumentDeletionJob]:
    """Claim due or lease-expired deletion jobs using PostgreSQL FOR UPDATE SKIP LOCKED."""
    if limit < 1:
        raise ValueError("limit must be at least 1.")
    if lease_seconds < 1:
        raise ValueError("lease_seconds must be at least 1.")

    current_time = now or utc_now()
    lease_expiry = current_time + timedelta(seconds=lease_seconds)

    due_jobs = list(
        db.scalars(
            select(DocumentDeletionJob)
            .where(
                or_(
                    and_(
                        DocumentDeletionJob.status == "PENDING",
                        DocumentDeletionJob.next_attempt_at <= current_time,
                    ),
                    and_(
                        DocumentDeletionJob.status == "PROCESSING",
                        DocumentDeletionJob.locked_until.is_not(None),
                        DocumentDeletionJob.locked_until <= current_time,
                    ),
                )
            )
            .order_by(
                DocumentDeletionJob.next_attempt_at.asc(),
                DocumentDeletionJob.created_at.asc(),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )

    if not due_jobs:
        db.rollback()
        return []

    for job in due_jobs:
        job.status = "PROCESSING"
        job.locked_by = worker_id[:128]
        job.locked_until = lease_expiry
        job.updated_at = current_time

    db.commit()
    return due_jobs


def process_deletion_batch(
    db: Session,
    *,
    storage: DocumentStorage,
    worker_id: str | None = None,
    limit: int = 50,
    lease_seconds: int = 300,
    base_backoff_seconds: int = 30,
    max_backoff_seconds: int = 3600,
    now: datetime | None = None,
) -> DeletionBatchResult:
    """Claim and process a batch of due deletion outbox jobs safely across concurrent workers."""
    active_worker_id = (worker_id or f"worker-{uuid.uuid4().hex[:12]}")[:128]
    claimed_jobs = claim_due_deletion_jobs(
        db,
        worker_id=active_worker_id,
        limit=limit,
        lease_seconds=lease_seconds,
        now=now,
    )

    succeeded = 0
    retried = 0
    failed = 0

    for claimed_job in claimed_jobs:
        try:
            storage.delete(claimed_job.storage_key)
            delete_error: Exception | None = None
        except Exception as exc:
            delete_error = exc

        finish_time = utc_now()
        locked_job = db.scalar(
            select(DocumentDeletionJob)
            .where(
                DocumentDeletionJob.id == claimed_job.id,
                DocumentDeletionJob.status == "PROCESSING",
                DocumentDeletionJob.locked_by == active_worker_id,
            )
            .with_for_update()
        )
        if locked_job is None:
            db.rollback()
            logger.warning(
                "Deletion job lease lost before state update: job_id=%s",
                claimed_job.id,
            )
            continue

        if delete_error is None:
            locked_job.status = "SUCCEEDED"
            locked_job.completed_at = finish_time
            locked_job.locked_until = None
            locked_job.locked_by = None
            locked_job.last_error_category = None
            locked_job.updated_at = finish_time
            db.commit()
            succeeded += 1
            logger.info(
                "Document deletion outbox job succeeded: job_id=%s reason=%s attempts=%s",
                locked_job.id,
                locked_job.reason,
                locked_job.attempts,
            )
            continue

        category = classify_deletion_error(delete_error)
        locked_job.attempts += 1
        locked_job.last_error_category = category
        locked_job.last_error_at = finish_time
        locked_job.locked_until = None
        locked_job.locked_by = None
        locked_job.updated_at = finish_time

        if locked_job.attempts >= locked_job.max_attempts:
            locked_job.status = "FAILED"
            db.commit()
            failed += 1
            logger.error(
                "Document deletion outbox job exhausted retries: job_id=%s reason=%s attempts=%s category=%s",
                locked_job.id,
                locked_job.reason,
                locked_job.attempts,
                category,
            )
        else:
            delay_seconds = compute_retry_backoff_seconds(
                attempts=locked_job.attempts,
                base_backoff_seconds=base_backoff_seconds,
                max_backoff_seconds=max_backoff_seconds,
            )
            locked_job.status = "PENDING"
            locked_job.next_attempt_at = finish_time + timedelta(seconds=delay_seconds)
            db.commit()
            retried += 1
            logger.warning(
                "Document deletion outbox job scheduled for retry: job_id=%s attempts=%s/%s category=%s delay_s=%s",
                locked_job.id,
                locked_job.attempts,
                locked_job.max_attempts,
                category,
                delay_seconds,
            )

    return DeletionBatchResult(
        claimed=len(claimed_jobs),
        succeeded=succeeded,
        retried=retried,
        failed=failed,
    )


def get_deletion_outbox_summary(
    db: Session,
    *,
    organization_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> DeletionOutboxSummary:
    """Return non-sensitive outbox counts scoped optionally by organization or workspace."""
    current_time = now or utc_now()
    filters = []
    if workspace_id is not None:
        filters.append(DocumentDeletionJob.workspace_id == workspace_id)
    if organization_id is not None:
        filters.append(DocumentDeletionJob.organization_id == organization_id)

    rows = db.execute(
        select(DocumentDeletionJob.status, func.count(DocumentDeletionJob.id))
        .where(*filters)
        .group_by(DocumentDeletionJob.status)
    ).all()
    counts = {str(row_status): int(cnt) for row_status, cnt in rows}

    overdue_pending = int(
        db.scalar(
            select(func.count(DocumentDeletionJob.id)).where(
                *filters,
                DocumentDeletionJob.status == "PENDING",
                DocumentDeletionJob.next_attempt_at <= current_time,
            )
        )
        or 0
    )

    return DeletionOutboxSummary(
        pending=counts.get("PENDING", 0),
        processing=counts.get("PROCESSING", 0),
        succeeded=counts.get("SUCCEEDED", 0),
        failed=counts.get("FAILED", 0),
        overdue_pending=overdue_pending,
    )


def list_deletion_jobs(
    db: Session,
    *,
    organization_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    status_filter: DeletionStatus | None = None,
    limit: int = 50,
) -> list[DocumentDeletionJob]:
    """List deletion outbox rows scoped optionally by tenant without exposing raw storage keys via DTOs."""
    bounded_limit = max(1, min(limit, 200))
    stmt = select(DocumentDeletionJob)
    if workspace_id is not None:
        stmt = stmt.where(DocumentDeletionJob.workspace_id == workspace_id)
    if organization_id is not None:
        stmt = stmt.where(DocumentDeletionJob.organization_id == organization_id)
    if status_filter is not None:
        stmt = stmt.where(DocumentDeletionJob.status == status_filter)
    stmt = stmt.order_by(DocumentDeletionJob.created_at.desc(), DocumentDeletionJob.id.desc()).limit(
        bounded_limit
    )
    return list(db.scalars(stmt))


def resolve_workspace_org_for_storage_key(
    db: Session,
    *,
    storage_key: str,
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Safely parse orgs/<org_id>/workspaces/<ws_id>/... and confirm workspace exists in DB."""
    parts = storage_key.split("/")
    if len(parts) < 5 or parts[0] != "orgs" or parts[2] != "workspaces":
        return None
    try:
        org_uuid = uuid.UUID(parts[1])
        ws_uuid = uuid.UUID(parts[3])
    except ValueError:
        return None

    ws = db.scalar(
        select(Workspace).where(
            Workspace.id == ws_uuid,
            Workspace.organization_id == org_uuid,
        )
    )
    if ws is None:
        return None
    return ws.organization_id, ws.id

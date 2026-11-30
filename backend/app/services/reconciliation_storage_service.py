from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.accounting import Document, DocumentDeletionJob
from app.models.tenancy import Workspace, utc_now
from app.services.deletion_outbox_service import (
    classify_deletion_error,
    enqueue_deletion_job,
    resolve_workspace_org_for_storage_key,
)
from app.services.storage_service import (
    DocumentStorage,
    StoredObjectInfo,
    build_workspace_storage_prefix,
)

logger = logging.getLogger(__name__)

ReconciliationMode = Literal["dry_run", "cleanup"]


class ReconciliationAbortedError(RuntimeError):
    """Raised when DB or storage checks fail so reconciliation aborts without deleting objects."""


@dataclass(frozen=True)
class OrphanObjectSummary:
    key_digest: str
    byte_size: int
    age_seconds: int
    action: Literal["reported_dry_run", "deleted", "queued_for_deletion", "delete_failed"]


@dataclass(frozen=True)
class StorageReconciliationReport:
    mode: ReconciliationMode
    scope_organization_id: uuid.UUID | None
    scope_workspace_id: uuid.UUID | None
    min_age_seconds: int
    scanned_storage_objects: int
    scanned_document_rows: int
    protected_pending_scan_count: int
    protected_pending_deletion_count: int
    skipped_within_grace_period_count: int
    orphan_storage_count: int
    deleted_orphan_count: int
    queued_orphan_count: int
    failed_orphan_delete_count: int
    missing_storage_object_count: int
    orphan_objects: tuple[OrphanObjectSummary, ...]
    missing_document_ids: tuple[uuid.UUID, ...]
    executed_at: datetime


def _digest_storage_key(storage_key: str) -> str:
    return hashlib.sha256(storage_key.encode("utf-8")).hexdigest()[:16]


def reconcile_document_storage(
    db: Session,
    *,
    storage: DocumentStorage,
    mode: ReconciliationMode = "dry_run",
    min_age_seconds: int = 3600,
    batch_size: int = 500,
    organization_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    deletion_max_attempts: int = 5,
    enqueue_on_delete_failure: bool = True,
    now: datetime | None = None,
) -> StorageReconciliationReport:
    """Safely detect and optionally clean up expired storage orphans while preserving active/pending records.

    - Defaults strictly to ``dry_run`` (no destructive deletes).
    - Aborts cleanly (deleting nothing) if any DB lookup or storage listing fails.
    - Never deletes objects younger than ``min_age_seconds`` or referenced by ``documents``
      or active/failed ``document_deletion_outbox`` entries.
    - Reports missing storage objects for non-INFECTED ``documents`` without altering DB records.
    """
    if mode not in {"dry_run", "cleanup"}:
        raise ValueError(f"Unsupported reconciliation mode: {mode!r}")
    if min_age_seconds < 1:
        raise ValueError("min_age_seconds must be at least 1.")
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")

    current_time = now or utc_now()
    resolved_org_id = organization_id

    try:
        if workspace_id is not None:
            ws = db.scalar(select(Workspace).where(Workspace.id == workspace_id))
            if ws is None:
                raise ReconciliationAbortedError(
                    "Scoped workspace was not found; aborting reconciliation."
                )
            if resolved_org_id is not None and ws.organization_id != resolved_org_id:
                raise ReconciliationAbortedError(
                    "Scoped workspace does not belong to specified organization; aborting reconciliation."
                )
            resolved_org_id = ws.organization_id

        doc_stmt = select(
            Document.id,
            Document.storage_key,
            Document.scan_status,
            Document.created_at,
        )
        outbox_stmt = select(DocumentDeletionJob.storage_key).where(
            DocumentDeletionJob.status.in_(("PENDING", "PROCESSING", "FAILED"))
        )

        if workspace_id is not None:
            doc_stmt = doc_stmt.where(Document.workspace_id == workspace_id)
            outbox_stmt = outbox_stmt.where(
                DocumentDeletionJob.workspace_id == workspace_id
            )
        elif resolved_org_id is not None:
            doc_stmt = doc_stmt.join(
                Workspace, Workspace.id == Document.workspace_id
            ).where(Workspace.organization_id == resolved_org_id)
            outbox_stmt = outbox_stmt.where(
                DocumentDeletionJob.organization_id == resolved_org_id
            )

        doc_rows = db.execute(doc_stmt).all()
        protected_outbox_keys = set(db.scalars(outbox_stmt).all())
    except ReconciliationAbortedError:
        raise
    except SQLAlchemyError as exc:
        logger.error(
            "Storage reconciliation DB query failed; aborting without deleting objects: type=%s",
            type(exc).__name__,
        )
        raise ReconciliationAbortedError(
            "Database check failed during storage reconciliation; no objects modified."
        ) from exc

    docs_by_key: dict[str, tuple[uuid.UUID, str, datetime]] = {
        str(row.storage_key): (row.id, str(row.scan_status), row.created_at)
        for row in doc_rows
    }

    storage_prefix: str | None = None
    if resolved_org_id is not None:
        storage_prefix = build_workspace_storage_prefix(
            organization_id=resolved_org_id,
            workspace_id=workspace_id,
        )

    present_storage_keys: set[str] = set()
    orphan_candidates: list[tuple[StoredObjectInfo, int]] = []
    scanned_storage_objects = 0
    protected_pending_scan_count = 0
    protected_pending_deletion_count = 0
    skipped_within_grace_period_count = 0
    orphan_storage_count = 0

    try:
        for obj in storage.list_objects(prefix=storage_prefix):
            scanned_storage_objects += 1
            present_storage_keys.add(obj.storage_key)

            doc_entry = docs_by_key.get(obj.storage_key)
            if doc_entry is not None:
                if doc_entry[1] == "PENDING":
                    protected_pending_scan_count += 1
                continue

            if obj.storage_key in protected_outbox_keys:
                protected_pending_deletion_count += 1
                continue

            age_seconds = max(0, int((current_time - obj.last_modified).total_seconds()))
            if age_seconds < min_age_seconds:
                skipped_within_grace_period_count += 1
                continue

            orphan_storage_count += 1
            if len(orphan_candidates) < batch_size:
                orphan_candidates.append((obj, age_seconds))
    except Exception as exc:
        logger.error(
            "Storage listing failed during reconciliation; aborting without deleting objects: type=%s",
            type(exc).__name__,
        )
        raise ReconciliationAbortedError(
            "Storage listing failed during reconciliation; no objects modified."
        ) from exc

    missing_document_ids: list[uuid.UUID] = []
    for storage_key, (doc_id, scan_status, created_at) in docs_by_key.items():
        if scan_status == "INFECTED":
            continue
        doc_age_seconds = max(0, int((current_time - created_at).total_seconds()))
        if doc_age_seconds < min_age_seconds:
            continue
        if storage_key not in present_storage_keys:
            try:
                head_info = storage.head_object(storage_key)
            except Exception as exc:
                logger.error(
                    "Storage head check failed during reconciliation; aborting: type=%s",
                    type(exc).__name__,
                )
                raise ReconciliationAbortedError(
                    "Storage verification failed during reconciliation; no objects modified."
                ) from exc
            if head_info is None:
                missing_document_ids.append(doc_id)

    orphan_summaries: list[OrphanObjectSummary] = []
    deleted_orphan_count = 0
    queued_orphan_count = 0
    failed_orphan_delete_count = 0

    for obj, age_seconds in orphan_candidates:
        digest = _digest_storage_key(obj.storage_key)
        if mode == "dry_run":
            orphan_summaries.append(
                OrphanObjectSummary(
                    key_digest=digest,
                    byte_size=obj.byte_size,
                    age_seconds=age_seconds,
                    action="reported_dry_run",
                )
            )
            continue

        try:
            storage.delete(obj.storage_key)
            deleted_orphan_count += 1
            orphan_summaries.append(
                OrphanObjectSummary(
                    key_digest=digest,
                    byte_size=obj.byte_size,
                    age_seconds=age_seconds,
                    action="deleted",
                )
            )
        except Exception as del_exc:
            action: Literal["queued_for_deletion", "delete_failed"] = "delete_failed"
            if enqueue_on_delete_failure:
                resolved_tenant = (
                    (resolved_org_id, workspace_id)
                    if resolved_org_id is not None and workspace_id is not None
                    else resolve_workspace_org_for_storage_key(
                        db, storage_key=obj.storage_key
                    )
                )
                if resolved_tenant is not None:
                    try:
                        enqueue_deletion_job(
                            db,
                            organization_id=resolved_tenant[0],
                            workspace_id=resolved_tenant[1],
                            storage_key=obj.storage_key,
                            reason="ORPHAN_CLEANUP",
                            max_attempts=deletion_max_attempts,
                            initial_error_category=classify_deletion_error(del_exc),
                        )
                        db.commit()
                        queued_orphan_count += 1
                        action = "queued_for_deletion"
                    except Exception:
                        db.rollback()
                        failed_orphan_delete_count += 1
                else:
                    failed_orphan_delete_count += 1
            else:
                failed_orphan_delete_count += 1

            orphan_summaries.append(
                OrphanObjectSummary(
                    key_digest=digest,
                    byte_size=obj.byte_size,
                    age_seconds=age_seconds,
                    action=action,
                )
            )

    logger.info(
        "Storage reconciliation completed: mode=%s scanned=%s docs=%s orphans=%s deleted=%s queued=%s failed_deletes=%s missing=%s protected_grace=%s protected_scan=%s protected_outbox=%s",
        mode,
        scanned_storage_objects,
        len(docs_by_key),
        orphan_storage_count,
        deleted_orphan_count,
        queued_orphan_count,
        failed_orphan_delete_count,
        len(missing_document_ids),
        skipped_within_grace_period_count,
        protected_pending_scan_count,
        protected_pending_deletion_count,
    )

    return StorageReconciliationReport(
        mode=mode,
        scope_organization_id=resolved_org_id,
        scope_workspace_id=workspace_id,
        min_age_seconds=min_age_seconds,
        scanned_storage_objects=scanned_storage_objects,
        scanned_document_rows=len(docs_by_key),
        protected_pending_scan_count=protected_pending_scan_count,
        protected_pending_deletion_count=protected_pending_deletion_count,
        skipped_within_grace_period_count=skipped_within_grace_period_count,
        orphan_storage_count=orphan_storage_count,
        deleted_orphan_count=deleted_orphan_count,
        queued_orphan_count=queued_orphan_count,
        failed_orphan_delete_count=failed_orphan_delete_count,
        missing_storage_object_count=len(missing_document_ids),
        orphan_objects=tuple(orphan_summaries),
        missing_document_ids=tuple(missing_document_ids),
        executed_at=current_time,
    )

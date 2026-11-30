from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections.abc import Sequence

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory
from app.services.deletion_outbox_service import (
    DeletionStatus,
    get_deletion_outbox_summary,
    list_deletion_jobs,
    process_deletion_batch,
)
from app.services.reconciliation_storage_service import (
    ReconciliationAbortedError,
    ReconciliationMode,
    reconcile_document_storage,
)
from app.services.storage_service import build_document_storage


def _parse_optional_uuid(raw: str | None) -> uuid.UUID | None:
    if raw is None:
        return None
    return uuid.UUID(raw)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.maintenance",
        description="NORUS BILLWISE document storage & deletion outbox maintenance CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    proc = subparsers.add_parser(
        "process-deletions",
        help="Claim and process due document deletion outbox jobs safely.",
    )
    proc.add_argument("--limit", type=int, default=None, help="Maximum jobs to process.")
    proc.add_argument("--worker-id", type=str, default=None, help="Explicit worker identifier.")

    rec = subparsers.add_parser(
        "reconcile-storage",
        help="Inspect or optionally clean up stale storage orphans (defaults to dry-run).",
    )
    rec.add_argument(
        "--mode",
        choices=["dry-run", "cleanup"],
        default=None,
        help="Reconciliation mode (defaults to ORPHAN_RECONCILIATION_MODE, normally dry_run).",
    )
    rec.add_argument(
        "--min-age-seconds",
        type=int,
        default=None,
        help="Minimum object age grace period before considering an object orphaned.",
    )
    rec.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Maximum eligible orphan objects evaluated/cleaned per run.",
    )
    rec.add_argument("--organization-id", type=str, default=None)
    rec.add_argument("--workspace-id", type=str, default=None)

    status_cmd = subparsers.add_parser(
        "deletion-status",
        help="Print sanitized deletion outbox summary counts and recent job metadata.",
    )
    status_cmd.add_argument("--organization-id", type=str, default=None)
    status_cmd.add_argument("--workspace-id", type=str, default=None)
    status_cmd.add_argument(
        "--status",
        choices=["PENDING", "PROCESSING", "SUCCEEDED", "FAILED"],
        default=None,
    )
    status_cmd.add_argument("--limit", type=int, default=20)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    settings = get_settings()
    configure_logging(settings.log_level)
    engine = create_db_engine(settings.database_url, echo=False)
    session_factory = create_session_factory(engine)

    try:
        storage = build_document_storage(settings)
        with session_factory() as db:
            if args.command == "process-deletions":
                result = process_deletion_batch(
                    db,
                    storage=storage,
                    worker_id=args.worker_id,
                    limit=args.limit or settings.document_deletion_batch_size,
                    lease_seconds=settings.document_deletion_lease_seconds,
                    base_backoff_seconds=settings.document_deletion_base_backoff_seconds,
                    max_backoff_seconds=settings.document_deletion_max_backoff_seconds,
                )
                print(
                    json.dumps(
                        {
                            "command": "process-deletions",
                            "storageBackend": settings.redacted_storage_target(),
                            "claimed": result.claimed,
                            "succeeded": result.succeeded,
                            "retried": result.retried,
                            "failed": result.failed,
                        }
                    )
                )
                return 0

            if args.command == "reconcile-storage":
                raw_mode = args.mode
                resolved_mode: ReconciliationMode = (
                    "cleanup"
                    if raw_mode == "cleanup"
                    else (
                        "dry_run"
                        if raw_mode == "dry-run"
                        else settings.orphan_reconciliation_mode
                    )
                )
                try:
                    report = reconcile_document_storage(
                        db,
                        storage=storage,
                        mode=resolved_mode,
                        min_age_seconds=(
                            args.min_age_seconds
                            if args.min_age_seconds is not None
                            else settings.orphan_reconciliation_min_age_seconds
                        ),
                        batch_size=(
                            args.batch_size
                            if args.batch_size is not None
                            else settings.orphan_reconciliation_batch_size
                        ),
                        organization_id=_parse_optional_uuid(args.organization_id),
                        workspace_id=_parse_optional_uuid(args.workspace_id),
                        deletion_max_attempts=settings.document_deletion_max_attempts,
                    )
                except ReconciliationAbortedError as exc:
                    print(
                        json.dumps(
                            {
                                "command": "reconcile-storage",
                                "aborted": True,
                                "reason": str(exc),
                            }
                        ),
                        file=sys.stderr,
                    )
                    return 2

                print(
                    json.dumps(
                        {
                            "command": "reconcile-storage",
                            "storageBackend": settings.redacted_storage_target(),
                            "mode": report.mode,
                            "minAgeSeconds": report.min_age_seconds,
                            "scannedStorageObjects": report.scanned_storage_objects,
                            "scannedDocumentRows": report.scanned_document_rows,
                            "protectedPendingScanCount": report.protected_pending_scan_count,
                            "protectedPendingDeletionCount": report.protected_pending_deletion_count,
                            "skippedWithinGracePeriodCount": report.skipped_within_grace_period_count,
                            "orphanStorageCount": report.orphan_storage_count,
                            "deletedOrphanCount": report.deleted_orphan_count,
                            "queuedOrphanCount": report.queued_orphan_count,
                            "failedOrphanDeleteCount": report.failed_orphan_delete_count,
                            "missingStorageObjectCount": report.missing_storage_object_count,
                            "missingDocumentIds": [str(doc_id) for doc_id in report.missing_document_ids],
                            "orphanObjects": [
                                {
                                    "keyDigest": item.key_digest,
                                    "byteSize": item.byte_size,
                                    "ageSeconds": item.age_seconds,
                                    "action": item.action,
                                }
                                for item in report.orphan_objects
                            ],
                        }
                    )
                )
                return 0

            if args.command == "deletion-status":
                org_id = _parse_optional_uuid(args.organization_id)
                ws_id = _parse_optional_uuid(args.workspace_id)
                status_filter: DeletionStatus | None = args.status
                summary = get_deletion_outbox_summary(
                    db,
                    organization_id=org_id,
                    workspace_id=ws_id,
                )
                jobs = list_deletion_jobs(
                    db,
                    organization_id=org_id,
                    workspace_id=ws_id,
                    status_filter=status_filter,
                    limit=args.limit,
                )
                print(
                    json.dumps(
                        {
                            "command": "deletion-status",
                            "storageBackend": settings.redacted_storage_target(),
                            "summary": {
                                "pending": summary.pending,
                                "processing": summary.processing,
                                "succeeded": summary.succeeded,
                                "failed": summary.failed,
                                "overduePending": summary.overdue_pending,
                            },
                            "items": [
                                {
                                    "id": str(job.id),
                                    "workspaceId": str(job.workspace_id),
                                    "documentId": str(job.document_id) if job.document_id else None,
                                    "reason": job.reason,
                                    "status": job.status,
                                    "attempts": job.attempts,
                                    "maxAttempts": job.max_attempts,
                                    "lastErrorCategory": job.last_error_category,
                                    "nextAttemptAt": job.next_attempt_at.isoformat(),
                                    "completedAt": (
                                        job.completed_at.isoformat() if job.completed_at else None
                                    ),
                                }
                                for job in jobs
                            ],
                        }
                    )
                )
                return 0
    finally:
        engine.dispose()

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

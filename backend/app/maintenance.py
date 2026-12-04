from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
import uuid
from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory
from app.models.tenancy import AuthRateLimitBucket, UserSession, utc_now
from app.services.deletion_outbox_service import (
    DeletionStatus,
    get_deletion_outbox_summary,
    list_deletion_jobs,
    process_deletion_batch,
)
from app.services.pilot_invite_service import (
    create_pilot_invitation,
    derive_pilot_invite_status,
    list_pilot_invitations,
    revoke_pilot_invitations,
)
from app.services.reconciliation_storage_service import (
    ReconciliationAbortedError,
    ReconciliationMode,
    reconcile_document_storage,
)
from app.services.scanner_service import build_document_scanner
from app.services.storage_service import StorageUnavailableError, build_document_storage

logger = logging.getLogger(__name__)


def _parse_optional_uuid(raw: str | None) -> uuid.UUID | None:
    if raw is None:
        return None
    return uuid.UUID(raw)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.maintenance",
        description="NORUS BILLWISE document storage, deletion worker, and pilot invitation CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    proc = subparsers.add_parser(
        "process-deletions",
        help="Claim and process due document deletion outbox jobs safely.",
    )
    proc.add_argument("--limit", type=int, default=None, help="Maximum jobs to process.")
    proc.add_argument("--worker-id", type=str, default=None, help="Explicit worker identifier.")

    worker = subparsers.add_parser(
        "run-deletion-worker",
        help="Run a long-lived deletion outbox polling worker with graceful signal shutdown.",
    )
    worker.add_argument(
        "--interval-seconds",
        type=int,
        default=30,
        help="Polling interval in seconds between batch runs (minimum 1).",
    )
    worker.add_argument("--limit", type=int, default=None, help="Maximum jobs per batch.")
    worker.add_argument("--worker-id", type=str, default=None, help="Explicit worker identifier.")
    worker.add_argument(
        "--once",
        action="store_true",
        help="Execute a single batch cycle and exit cleanly.",
    )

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

    create_invite = subparsers.add_parser(
        "create-pilot-invite",
        help="Issue an expiring single-use email-bound pilot registration token (printed once).",
    )
    create_invite.add_argument("--email", required=True, help="Invited pilot user email.")
    create_invite.add_argument(
        "--organization-name",
        default=None,
        help="Optional authorized organization name restriction.",
    )
    create_invite.add_argument(
        "--issued-by",
        default="ops-cli",
        help="Operator identifier recorded as issuer.",
    )
    create_invite.add_argument(
        "--expires-hours",
        type=int,
        default=None,
        help="Validity duration in hours (defaults to PILOT_INVITATION_EXPIRE_HOURS).",
    )
    create_invite.add_argument(
        "--note",
        default=None,
        help="Optional operator note stored on the pilot invitation.",
    )

    list_invites = subparsers.add_parser(
        "list-pilot-invites",
        help="List pilot invitations without exposing token hashes or plaintext tokens.",
    )
    list_invites.add_argument(
        "--include-inactive",
        action="store_true",
        help="Include used, revoked, and expired pilot invitations.",
    )
    list_invites.add_argument("--limit", type=int, default=100)

    revoke_invite = subparsers.add_parser(
        "revoke-pilot-invite",
        help="Revoke active unconsumed pilot invitations by ID or email.",
    )
    revoke_target = revoke_invite.add_mutually_exclusive_group(required=True)
    revoke_target.add_argument("--id", type=str, default=None, help="Pilot invitation UUID.")
    revoke_target.add_argument("--email", type=str, default=None, help="Invited email address.")

    prune_auth = subparsers.add_parser(
        "prune-expired-auth-state",
        help="Inspect or prune expired/revoked sessions and stale auth rate-limit buckets (dry-run default).",
    )
    prune_auth.add_argument(
        "--retention-days",
        type=int,
        default=30,
        help="Minimum age in days after expiry/revocation/update before pruning (minimum 1).",
    )
    prune_auth.add_argument(
        "--apply",
        action="store_true",
        help="Actually delete eligible expired records (defaults to read-only dry-run).",
    )

    subparsers.add_parser(
        "ops-health-summary",
        help="Emit a sanitized JSON operational summary (DB, scanner, storage, deletion outbox, auth state).",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    settings = get_settings()
    configure_logging(
        settings.log_level,
        log_format=settings.effective_log_format,
        app_env=settings.app_env,
    )
    engine = create_db_engine(
        settings.database_url,
        echo=False,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_recycle=settings.db_pool_recycle_seconds,
        statement_timeout_ms=settings.db_statement_timeout_ms,
        ssl_mode=settings.effective_db_ssl_mode,
    )
    session_factory = create_session_factory(engine)

    try:
        if args.command == "create-pilot-invite":
            expires_hours = (
                args.expires_hours
                if args.expires_hours is not None
                else settings.pilot_invitation_expire_hours
            )
            with session_factory() as db:
                invite, raw_token = create_pilot_invitation(
                    db,
                    invited_email=args.email,
                    issued_by=args.issued_by,
                    allowed_organization_name=args.organization_name,
                    note=args.note,
                    expires_hours=expires_hours,
                )
            print(
                json.dumps(
                    {
                        "command": "create-pilot-invite",
                        "id": str(invite.id),
                        "invitedEmail": invite.invited_email,
                        "allowedOrganizationName": invite.allowed_organization_name,
                        "issuedBy": invite.issued_by,
                        "expiresAt": invite.expires_at.isoformat(),
                        "token": raw_token,
                    }
                )
            )
            return 0

        if args.command == "list-pilot-invites":
            with session_factory() as db:
                invites = list_pilot_invitations(
                    db,
                    include_inactive=bool(args.include_inactive),
                    limit=args.limit,
                )
            print(
                json.dumps(
                    {
                        "command": "list-pilot-invites",
                        "items": [
                            {
                                "id": str(item.id),
                                "invitedEmail": item.invited_email,
                                "allowedOrganizationName": item.allowed_organization_name,
                                "issuedBy": item.issued_by,
                                "status": derive_pilot_invite_status(item),
                                "expiresAt": item.expires_at.isoformat(),
                                "usedAt": item.used_at.isoformat() if item.used_at else None,
                                "revokedAt": item.revoked_at.isoformat() if item.revoked_at else None,
                                "createdAt": item.created_at.isoformat(),
                            }
                            for item in invites
                        ],
                    }
                )
            )
            return 0

        if args.command == "revoke-pilot-invite":
            with session_factory() as db:
                revoked_count = revoke_pilot_invitations(
                    db,
                    invite_id=_parse_optional_uuid(args.id),
                    email=args.email,
                )
            print(
                json.dumps(
                    {
                        "command": "revoke-pilot-invite",
                        "revokedCount": revoked_count,
                    }
                )
            )
            return 0

        if args.command == "prune-expired-auth-state":
            retention_days = max(1, int(args.retention_days))
            cutoff = utc_now() - timedelta(days=retention_days)
            stale_session_filter = (UserSession.expires_at < cutoff) | (
                UserSession.revoked_at.is_not(None) & (UserSession.revoked_at < cutoff)
            )
            stale_bucket_filter = (
                AuthRateLimitBucket.updated_at < cutoff
            ) & (
                AuthRateLimitBucket.blocked_until.is_(None)
                | (AuthRateLimitBucket.blocked_until < cutoff)
            )
            with session_factory() as db:
                eligible_sessions = int(
                    db.scalar(
                        select(func.count(UserSession.id)).where(stale_session_filter)
                    )
                    or 0
                )
                eligible_buckets = int(
                    db.scalar(
                        select(func.count(AuthRateLimitBucket.bucket_key)).where(
                            stale_bucket_filter
                        )
                    )
                    or 0
                )
                deleted_sessions = 0
                deleted_buckets = 0
                if args.apply:
                    deleted_sessions = int(
                        db.execute(
                            delete(UserSession)
                            .where(stale_session_filter)
                            .execution_options(synchronize_session=False)
                        ).rowcount
                        or 0
                    )
                    deleted_buckets = int(
                        db.execute(
                            delete(AuthRateLimitBucket)
                            .where(stale_bucket_filter)
                            .execution_options(synchronize_session=False)
                        ).rowcount
                        or 0
                    )
                    db.commit()
                    logger.info(
                        "Pruned expired auth state: retention_days=%d sessions=%d buckets=%d",
                        retention_days,
                        deleted_sessions,
                        deleted_buckets,
                    )
            print(
                json.dumps(
                    {
                        "command": "prune-expired-auth-state",
                        "mode": "apply" if args.apply else "dry_run",
                        "retentionDays": retention_days,
                        "cutoff": cutoff.isoformat(),
                        "eligibleSessions": eligible_sessions,
                        "eligibleRateLimitBuckets": eligible_buckets,
                        "deletedSessions": deleted_sessions,
                        "deletedRateLimitBuckets": deleted_buckets,
                    }
                )
            )
            return 0

        storage = build_document_storage(settings)

        if args.command == "ops-health-summary":
            now = utc_now()
            db_ok = True
            active_sessions = 0
            outbox_summary = {
                "pending": 0,
                "processing": 0,
                "succeeded": 0,
                "failed": 0,
                "overduePending": 0,
            }
            try:
                with session_factory() as db:
                    db.execute(text("SELECT 1"))
                    summary = get_deletion_outbox_summary(db)
                    outbox_summary = {
                        "pending": summary.pending,
                        "processing": summary.processing,
                        "succeeded": summary.succeeded,
                        "failed": summary.failed,
                        "overduePending": summary.overdue_pending,
                    }
                    active_sessions = int(
                        db.scalar(
                            select(func.count(UserSession.id)).where(
                                UserSession.revoked_at.is_(None),
                                UserSession.rotated_at.is_(None),
                                UserSession.expires_at > now,
                            )
                        )
                        or 0
                    )
            except (SQLAlchemyError, OSError):
                db_ok = False

            storage_ok = True
            try:
                storage.check_ready()
            except (StorageUnavailableError, OSError, Exception):
                storage_ok = False

            scanner = build_document_scanner(settings)
            ping_fn = getattr(scanner, "ping", None)
            if callable(ping_fn):
                try:
                    scanner_status = (
                        "connected"
                        if ping_fn(timeout_seconds=min(float(settings.clamav_timeout_seconds), 3.0))
                        else "unreachable"
                    )
                except Exception:
                    scanner_status = "unreachable"
            elif settings.document_scanner_mode == "dev_stub_clean" and scanner is not None:
                scanner_status = "stub"
            else:
                scanner_status = "disabled"

            healthy = db_ok and storage_ok and scanner_status in {"connected", "stub"}
            print(
                json.dumps(
                    {
                        "command": "ops-health-summary",
                        "environment": settings.app_env,
                        "registrationMode": settings.effective_registration_mode,
                        "databaseTarget": settings.redacted_database_target(),
                        "storageTarget": settings.redacted_storage_target(),
                        "database": "connected" if db_ok else "unreachable",
                        "storage": "accessible" if storage_ok else "unreachable",
                        "scanner": scanner_status,
                        "activeSessions": active_sessions,
                        "deletionOutbox": outbox_summary,
                        "healthy": healthy,
                    }
                )
            )
            return 0 if healthy else 2

        if args.command == "run-deletion-worker":
            interval_seconds = max(1, int(args.interval_seconds))
            stop_event = threading.Event()

            def _handle_stop(signum: int, _frame: object) -> None:
                logger.info("Received signal %s; stopping deletion outbox worker.", signum)
                stop_event.set()

            if threading.current_thread() is threading.main_thread():
                signal.signal(signal.SIGTERM, _handle_stop)
                signal.signal(signal.SIGINT, _handle_stop)

            logger.info(
                "Starting deletion outbox worker interval_seconds=%d storage=%s",
                interval_seconds,
                settings.redacted_storage_target(),
            )
            while not stop_event.is_set():
                try:
                    with session_factory() as db:
                        result = process_deletion_batch(
                            db,
                            storage=storage,
                            worker_id=args.worker_id,
                            limit=args.limit or settings.document_deletion_batch_size,
                            lease_seconds=settings.document_deletion_lease_seconds,
                            base_backoff_seconds=settings.document_deletion_base_backoff_seconds,
                            max_backoff_seconds=settings.document_deletion_max_backoff_seconds,
                        )
                    if result.claimed > 0 or args.once:
                        logger.info(
                            "Deletion batch processed: claimed=%d succeeded=%d retried=%d failed=%d",
                            result.claimed,
                            result.succeeded,
                            result.retried,
                            result.failed,
                        )
                except Exception as exc:
                    logger.error(
                        "Deletion worker cycle failed: type=%s",
                        type(exc).__name__,
                    )
                if args.once:
                    break
                stop_event.wait(timeout=interval_seconds)
            return 0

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

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from app.schemas.base import ApiModel

DocumentScanStatus = Literal["PENDING", "CLEAN", "INFECTED", "SKIPPED_DEV", "FAILED"]


class DocumentDto(ApiModel):
    """Public document metadata DTO; never exposes internal storage_key or filesystem paths."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    uploaded_by_user_id: uuid.UUID
    original_filename: str
    mime_type: str
    byte_size: int
    sha256_checksum: str
    page_count: int
    scan_status: DocumentScanStatus
    created_at: datetime


class DocumentUploadResponse(ApiModel):
    document: DocumentDto
    invoice_id: uuid.UUID | None = None


DeletionJobStatus = Literal["PENDING", "PROCESSING", "SUCCEEDED", "FAILED"]
DeletionJobReason = Literal[
    "INFECTED_QUARANTINE_PURGE",
    "UPLOAD_ROLLBACK_CLEANUP",
    "ORPHAN_CLEANUP",
    "DOCUMENT_DELETE",
]


class DocumentDeletionJobDto(ApiModel):
    """Sanitized deletion outbox job DTO; never exposes storage_key or filesystem paths."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    document_id: uuid.UUID | None = None
    reason: DeletionJobReason
    status: DeletionJobStatus
    attempts: int
    max_attempts: int
    next_attempt_at: datetime
    last_error_category: str | None = None
    last_error_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime


class DeletionOutboxSummaryDto(ApiModel):
    pending: int
    processing: int
    succeeded: int
    failed: int
    overdue_pending: int


class DeletionOutboxStatusResponse(ApiModel):
    summary: DeletionOutboxSummaryDto
    items: list[DocumentDeletionJobDto]


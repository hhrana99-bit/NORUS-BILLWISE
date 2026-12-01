from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import uuid
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.cookies import CSRF_COOKIE_NAME
from app.core.errors import AppError
from app.maintenance import main as maintenance_main
from app.main import create_app
from app.models.accounting import Document, DocumentDeletionJob
from app.models.review import AuditEvent
from app.schemas.documents import DeletionOutboxStatusResponse, DocumentDeletionJobDto
from app.services.deletion_outbox_service import (
    classify_deletion_error,
    compute_retry_backoff_seconds,
    enqueue_deletion_job,
    get_deletion_outbox_summary,
    process_deletion_batch,
)
from app.services.document_service import upload_workspace_document
from app.services.reconciliation_storage_service import (
    ReconciliationAbortedError,
    reconcile_document_storage,
)
from app.services.scanner_service import DocumentScanResult
from app.api.v1.documents import get_document_storage
from app.services.storage_service import (
    MAX_DOCUMENT_BYTES,
    STREAM_CHUNK_SIZE,
    LocalFilesystemStorage,
    S3DocumentStorage,
    StorageUnavailableError,
    build_document_storage,
    build_workspace_document_storage_key,
    validate_declared_upload_type,
    verify_magic_bytes_match_format,
)
from tests.conftest import TEST_DB_URL, TEST_JWT_SECRET
from tests.test_documents import (
    _TrackingChunkedStream,
    _csrf_headers,
    _onboard_to_workspace,
    _pdf_bytes,
    _register_user,
)
from tests.test_migrations import (
    MigrationTestSafetyError,
    validate_destructive_migration_target,
)


class FakeS3ClientError(Exception):
    """Minimal botocore ClientError-compatible exception for offline/CI mocked S3 tests."""

    def __init__(self, *, code: str, status_code: int, message: str = "S3 error") -> None:
        super().__init__(message)
        self.response = {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status_code},
        }


class _MockS3Body:
    def __init__(self, data: bytes, *, fail_after_chunks: int | None = None) -> None:
        self._data = data
        self._fail_after_chunks = fail_after_chunks
        self.closed = False
        self.chunk_sizes_requested: list[int] = []

    def iter_chunks(self, chunk_size: int = STREAM_CHUNK_SIZE) -> Iterator[bytes]:
        self.chunk_sizes_requested.append(chunk_size)
        chunks_yielded = 0
        for offset in range(0, len(self._data), chunk_size):
            if self._fail_after_chunks is not None and chunks_yielded >= self._fail_after_chunks:
                raise FakeS3ClientError(
                    code="InternalError",
                    status_code=500,
                    message="Simulated stream reset",
                )
            chunks_yielded += 1
            yield self._data[offset : offset + chunk_size]

    def close(self) -> None:
        self.closed = True


class MockS3Client:
    """Thread-safe in-memory S3 client supporting SSE tracking, pagination, and fault injection."""

    def __init__(self, *, expected_bucket: str) -> None:
        self.expected_bucket = expected_bucket
        self._lock = threading.Lock()
        self.objects: dict[str, tuple[bytes, datetime, dict[str, object]]] = {}
        self.put_calls: list[dict[str, object]] = []
        self.delete_calls: list[str] = []
        self.fail_put: Exception | None = None
        self.fail_delete: Exception | None = None
        self.fail_list: Exception | None = None
        self.fail_stream_after_chunks: int | None = None
        self.page_size: int = 1000
        self.last_body: _MockS3Body | None = None

    def _check_bucket(self, bucket: str) -> None:
        if bucket != self.expected_bucket:
            raise FakeS3ClientError(code="NoSuchBucket", status_code=404)

    def put_object(self, **kwargs: object) -> dict[str, object]:
        self._check_bucket(str(kwargs["Bucket"]))
        if self.fail_put is not None:
            raise self.fail_put
        body_fp = kwargs["Body"]
        assert hasattr(body_fp, "read")
        payload = body_fp.read()
        content_len = int(kwargs["ContentLength"])
        assert len(payload) == content_len
        assert "ACL" not in kwargs

        key = str(kwargs["Key"])
        meta = {
            "ServerSideEncryption": kwargs.get("ServerSideEncryption"),
            "SSEKMSKeyId": kwargs.get("SSEKMSKeyId"),
            "ContentType": kwargs.get("ContentType"),
        }
        with self._lock:
            self.put_calls.append({"Key": key, "ContentLength": content_len, **meta})
            self.objects[key] = (payload, datetime.now(timezone.utc), meta)
        return {"ETag": f'"{hashlib.md5(payload).hexdigest()}"'}

    def get_object(self, **kwargs: object) -> dict[str, object]:
        self._check_bucket(str(kwargs["Bucket"]))
        key = str(kwargs["Key"])
        with self._lock:
            entry = self.objects.get(key)
        if entry is None:
            raise FakeS3ClientError(code="NoSuchKey", status_code=404)
        body = _MockS3Body(entry[0], fail_after_chunks=self.fail_stream_after_chunks)
        self.last_body = body
        return {"Body": body, "ContentLength": len(entry[0])}

    def head_object(self, **kwargs: object) -> dict[str, object]:
        self._check_bucket(str(kwargs["Bucket"]))
        key = str(kwargs["Key"])
        with self._lock:
            entry = self.objects.get(key)
        if entry is None:
            raise FakeS3ClientError(code="404", status_code=404)
        return {"ContentLength": len(entry[0]), "LastModified": entry[1]}

    def delete_object(self, **kwargs: object) -> dict[str, object]:
        self._check_bucket(str(kwargs["Bucket"]))
        key = str(kwargs["Key"])
        if self.fail_delete is not None:
            raise self.fail_delete
        with self._lock:
            self.delete_calls.append(key)
            self.objects.pop(key, None)
        return {"ResponseMetadata": {"HTTPStatusCode": 204}}

    def list_objects_v2(self, **kwargs: object) -> dict[str, object]:
        self._check_bucket(str(kwargs["Bucket"]))
        if self.fail_list is not None:
            raise self.fail_list
        prefix = str(kwargs.get("Prefix") or "")
        limit = min(int(kwargs.get("MaxKeys") or 1000), self.page_size)
        token = kwargs.get("ContinuationToken")
        start_idx = int(str(token)) if token is not None else 0

        with self._lock:
            matching = sorted(
                (key, len(data), mtime)
                for key, (data, mtime, _meta) in self.objects.items()
                if key.startswith(prefix)
            )

        page = matching[start_idx : start_idx + limit]
        next_idx = start_idx + len(page)
        is_truncated = next_idx < len(matching)
        resp: dict[str, object] = {
            "Contents": [
                {"Key": key, "Size": size, "LastModified": mtime}
                for key, size, mtime in page
            ],
            "IsTruncated": is_truncated,
        }
        if is_truncated:
            resp["NextContinuationToken"] = str(next_idx)
        return resp

    def set_object_mtime(self, key: str, mtime: datetime) -> None:
        with self._lock:
            data, _old_mtime, meta = self.objects[key]
            self.objects[key] = (data, mtime, meta)


# ---------------------------------------------------------------------------
# Offline unit tests (local filesystem + mocked S3 + outbox math)
# ---------------------------------------------------------------------------


def test_local_storage_lifecycle_listing_delete_and_io_error_semantics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    org1 = uuid.UUID("11111111-1111-1111-1111-111111111111")
    org2 = uuid.UUID("22222222-2222-2222-2222-222222222222")
    ws1 = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    doc1 = uuid.uuid4()
    doc2 = uuid.uuid4()

    key1 = build_workspace_document_storage_key(
        organization_id=org1, workspace_id=ws1, document_id=doc1, canonical_ext=".pdf"
    )
    key2 = build_workspace_document_storage_key(
        organization_id=org2, workspace_id=ws1, document_id=doc2, canonical_ext=".pdf"
    )
    payload = _pdf_bytes(4096)

    storage.save_stream(storage_key=key1, stream=io.BytesIO(payload))
    storage.save_stream(storage_key=key2, stream=io.BytesIO(payload))

    # Active upload .part temp files must never be surfaced by list_objects
    temp_part = tmp_path / "orgs" / str(org1) / "workspaces" / str(ws1) / ".upload_in_flight.part"
    temp_part.write_bytes(b"partial-upload")

    info = storage.head_object(key1)
    assert info is not None
    assert info.storage_key == key1
    assert info.byte_size == len(payload)
    assert storage.exists(key1) is True

    org1_objects = list(storage.list_objects(prefix=f"orgs/{org1}"))
    assert [o.storage_key for o in org1_objects] == [key1]

    # Idempotent delete returns True when removed and False when absent
    assert storage.delete(key1) is True
    assert storage.delete(key1) is False
    assert storage.head_object(key1) is None

    # Non-missing OSError must raise StorageUnavailableError (never silent pass!)
    def _boom_unlink(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("read-only storage mount")

    monkeypatch.setattr(Path, "unlink", _boom_unlink)
    with pytest.raises(StorageUnavailableError) as del_err:
        storage.delete(key2)
    assert del_err.value.status_code == 503
    assert del_err.value.error_category == "local_io_error"
    assert str(tmp_path) not in del_err.value.message


def test_s3_storage_streaming_sse_prefix_pagination_and_error_handling() -> None:
    mock_client = MockS3Client(expected_bucket="norus-docs-private")
    mock_client.page_size = 1
    storage = S3DocumentStorage(
        bucket="norus-docs-private",
        region="ap-south-1",
        key_prefix="env/pilot",
        server_side_encryption="aws:kms",
        kms_key_id="arn:aws:kms:ap-south-1:111122223333:key/abc",
        client=mock_client,
    )
    assert not hasattr(storage, "generate_presigned_url")

    org_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    doc1 = uuid.uuid4()
    doc2 = uuid.uuid4()
    key1 = build_workspace_document_storage_key(
        organization_id=org_id, workspace_id=ws_id, document_id=doc1, canonical_ext=".pdf"
    )
    key2 = build_workspace_document_storage_key(
        organization_id=org_id, workspace_id=ws_id, document_id=doc2, canonical_ext=".pdf"
    )

    # 1. Multi-chunk streaming upload + SHA-256 + SSE-KMS verification
    stream = _TrackingChunkedStream(b"%PDF-1.7\n", b"X", 180_000)
    stored = storage.save_stream(storage_key=key1, stream=stream)
    assert max(stream.read_sizes) <= STREAM_CHUNK_SIZE
    assert stored.byte_size == 180_000
    assert stored.storage_key == key1
    assert mock_client.put_calls[0]["Key"] == f"env/pilot/{key1}"
    assert mock_client.put_calls[0]["ServerSideEncryption"] == "aws:kms"
    assert (
        mock_client.put_calls[0]["SSEKMSKeyId"]
        == "arn:aws:kms:ap-south-1:111122223333:key/abc"
    )

    # 2. Bad magic bytes or oversize abort BEFORE calling put_object
    pdf_spec, _ = validate_declared_upload_type(
        raw_filename="invoice.pdf", declared_content_type="application/pdf"
    )
    initial_puts = len(mock_client.put_calls)
    with pytest.raises(AppError) as bad_magic:
        storage.save_stream(
            storage_key=key2,
            stream=io.BytesIO(b"<html/>not a pdf"),
            header_validator=lambda hdr: verify_magic_bytes_match_format(hdr, pdf_spec),
        )
    assert bad_magic.value.status_code == 415
    assert len(mock_client.put_calls) == initial_puts

    oversize_stream = _TrackingChunkedStream(b"%PDF-1.7\n", b"Z", MAX_DOCUMENT_BYTES + 1024)
    with pytest.raises(AppError) as too_big:
        storage.save_stream(storage_key=key2, stream=oversize_stream)
    assert too_big.value.status_code == 413
    assert len(mock_client.put_calls) == initial_puts

    # 3. Streaming download in <= 64 KB chunks and body.close()
    downloaded = bytearray()
    for chunk in storage.open_stream(key1):
        assert len(chunk) <= STREAM_CHUNK_SIZE
        downloaded.extend(chunk)
    assert len(downloaded) == 180_000
    assert hashlib.sha256(downloaded).hexdigest() == stored.sha256_checksum
    assert mock_client.last_body is not None and mock_client.last_body.closed is True

    # 4. Paginated list_objects strips prefix and respects workspace boundaries
    storage.save_stream(storage_key=key2, stream=io.BytesIO(_pdf_bytes(512)))
    listed = list(storage.list_objects(prefix=f"orgs/{org_id}/workspaces/{ws_id}"))
    assert sorted(item.storage_key for item in listed) == sorted([key1, key2])

    # 5. Missing key maps to 404 DOCUMENT_CONTENT_NOT_FOUND; upstream error maps to 503 without key leak
    missing_key = build_workspace_document_storage_key(
        organization_id=org_id, workspace_id=ws_id, document_id=uuid.uuid4(), canonical_ext=".pdf"
    )
    with pytest.raises(AppError) as not_found_exc:
        storage.open_stream(missing_key)
    assert not_found_exc.value.status_code == 404
    assert not_found_exc.value.code == "DOCUMENT_CONTENT_NOT_FOUND"

    mock_client.fail_delete = FakeS3ClientError(code="InternalError", status_code=500)
    with pytest.raises(StorageUnavailableError) as del_fail:
        storage.delete(key1)
    assert del_fail.value.error_category == "storage_upstream_5xx"
    assert "norus-docs-private" not in del_fail.value.message
    mock_client.fail_delete = None

    assert storage.delete(key1) is True
    assert storage.exists(key1) is False


def test_build_document_storage_selects_configured_adapter(tmp_path: Path) -> None:
    local_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=TEST_DB_URL,
        jwt_secret_key=TEST_JWT_SECRET,
        document_storage_backend="local",
        document_storage_root=str(tmp_path),
    )
    local_adapter = build_document_storage(local_settings)
    assert isinstance(local_adapter, LocalFilesystemStorage)

    s3_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=TEST_DB_URL,
        jwt_secret_key=TEST_JWT_SECRET,
        document_storage_backend="s3",
        s3_bucket="unit-test-bucket",
        s3_region="ap-south-1",
        s3_endpoint_url="http://127.0.0.1:9000",
        s3_use_path_style=True,
    )
    s3_adapter = build_document_storage(s3_settings)
    assert isinstance(s3_adapter, S3DocumentStorage)
    assert s3_adapter.bucket == "unit-test-bucket"


def test_deletion_backoff_and_dto_never_exposes_storage_key() -> None:
    assert compute_retry_backoff_seconds(attempts=1, base_backoff_seconds=30, max_backoff_seconds=300) == 30
    assert compute_retry_backoff_seconds(attempts=2, base_backoff_seconds=30, max_backoff_seconds=300) == 60
    assert compute_retry_backoff_seconds(attempts=3, base_backoff_seconds=30, max_backoff_seconds=300) == 120
    assert compute_retry_backoff_seconds(attempts=10, base_backoff_seconds=30, max_backoff_seconds=300) == 300
    assert classify_deletion_error(StorageUnavailableError(error_category="storage_timeout")) == "storage_timeout"

    now = datetime.now(timezone.utc)
    fake_job_no_doc = DocumentDeletionJob(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        document_id=None,
        storage_key="orgs/secret/workspaces/secret/file.pdf",
        reason="INFECTED_QUARANTINE_PURGE",
        status="PENDING",
        attempts=1,
        max_attempts=5,
        next_attempt_at=now,
        last_error_category="storage_timeout",
        last_error_at=now,
        completed_at=None,
        created_at=now,
    )
    fake_job_with_doc = DocumentDeletionJob(
        id=uuid.uuid4(),
        organization_id=fake_job_no_doc.organization_id,
        workspace_id=fake_job_no_doc.workspace_id,
        document_id=uuid.uuid4(),
        storage_key="orgs/secret/workspaces/secret/file2.pdf",
        reason="UPLOAD_ROLLBACK_CLEANUP",
        status="FAILED",
        attempts=5,
        max_attempts=5,
        next_attempt_at=now,
        last_error_category="storage_upstream_5xx",
        last_error_at=now,
        completed_at=None,
        created_at=now,
    )
    response_model = DeletionOutboxStatusResponse(
        summary={
            "pending": 1,
            "processing": 0,
            "succeeded": 0,
            "failed": 1,
            "overdue_pending": 1,
        },
        items=[
            DocumentDeletionJobDto.model_validate(fake_job_no_doc),
            DocumentDeletionJobDto.model_validate(fake_job_with_doc),
        ],
    )

    # Pydantic Python mode retains uuid.UUID/datetime fields; HTTP & JSON paths must serialize cleanly.
    dumped_json_mode = response_model.model_dump(mode="json", by_alias=True)
    serialized_from_json_mode = json.dumps(dumped_json_mode)
    serialized_from_model_json = response_model.model_dump_json(by_alias=True)
    encoded_for_fastapi = jsonable_encoder(response_model.model_dump(by_alias=True))
    serialized_from_fastapi = json.dumps(encoded_for_fastapi)

    assert DeletionOutboxStatusResponse.model_validate_json(serialized_from_model_json) == response_model
    assert DeletionOutboxStatusResponse.model_validate(dumped_json_mode) == response_model
    assert DeletionOutboxStatusResponse.model_validate(encoded_for_fastapi) == response_model
    assert uuid.UUID(dumped_json_mode["items"][0]["id"]) == fake_job_no_doc.id
    assert uuid.UUID(dumped_json_mode["items"][0]["workspaceId"]) == fake_job_no_doc.workspace_id
    assert dumped_json_mode["items"][0]["documentId"] is None
    assert uuid.UUID(dumped_json_mode["items"][1]["documentId"]) == fake_job_with_doc.document_id

    for payload in (
        serialized_from_json_mode,
        serialized_from_model_json,
        serialized_from_fastapi,
    ):
        assert "storageKey" not in payload
        assert "storage_key" not in payload
        assert "orgs/secret" not in payload


# ---------------------------------------------------------------------------
# PostgreSQL 16 Fixtures for Lifecycle, Outbox & Reconciliation Tests
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pg_test_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL", "").strip()
    require_pg = os.environ.get("NORUS_REQUIRE_POSTGRES_TESTS", "").strip() == "1"
    if not raw:
        if require_pg:
            pytest.fail(
                "TEST_DATABASE_URL is required when NORUS_REQUIRE_POSTGRES_TESTS=1.",
                pytrace=False,
            )
        pytest.skip("TEST_DATABASE_URL not set; skipping PostgreSQL storage lifecycle tests.")

    try:
        validated = validate_destructive_migration_target(
            raw,
            allow_destructive=True,
            require_postgres_tests=require_pg,
        )
    except MigrationTestSafetyError as exc:
        pytest.fail(f"Unsafe TEST_DATABASE_URL: {exc}", pytrace=False)

    assert validated is not None
    return validated


@pytest.fixture
def storage_root(tmp_path: Path) -> Path:
    root = tmp_path / "lifecycle_docs"
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def pg_settings(pg_test_url: str, storage_root: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=pg_test_url,
        jwt_secret_key=TEST_JWT_SECRET,
        cookie_secure=False,
        cors_origins=["http://localhost:3000"],
        log_level="WARNING",
        document_storage_backend="local",
        document_storage_root=str(storage_root),
        document_scanner_mode="disabled",
    )


@pytest.fixture
def db_session_factory(pg_test_url: str) -> Generator[sessionmaker[Session], None, None]:
    engine = create_engine(pg_test_url, pool_pre_ping=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield factory
    engine.dispose()


@pytest.fixture
def db_session(db_session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    with db_session_factory() as session:
        yield session


def _clear_rate_limit_buckets(pg_test_url: str) -> None:
    clean_engine = create_engine(pg_test_url, pool_pre_ping=True)
    try:
        with clean_engine.begin() as conn:
            conn.execute(text("DELETE FROM auth_rate_limit_buckets"))
    finally:
        clean_engine.dispose()


@pytest.fixture
def reset_rate_limit_buckets(pg_test_url: str) -> Generator[None, None, None]:
    _clear_rate_limit_buckets(pg_test_url)
    yield
    _clear_rate_limit_buckets(pg_test_url)


@pytest.fixture
def make_client(
    pg_settings: Settings,
    reset_rate_limit_buckets: None,
) -> Generator[Callable[..., TestClient], None, None]:
    stack = ExitStack()

    def _factory(*, custom_settings: Settings | None = None) -> TestClient:
        get_settings.cache_clear()
        app = create_app(custom_settings or pg_settings)
        return stack.enter_context(TestClient(app))

    yield _factory
    stack.close()
    get_settings.cache_clear()


class _InfectedStubScanner:
    def scan_stream(self, chunks: Iterator[bytes]) -> DocumentScanResult:
        for _ in chunks:
            pass
        return DocumentScanResult(
            verdict="INFECTED",
            scanner_engine="mock_clamav",
            outcome_category="malware_detected",
        )


# ---------------------------------------------------------------------------
# PostgreSQL 16 Outbox, Concurrency, RBAC & Reconciliation Integration Tests
# ---------------------------------------------------------------------------


def test_infected_delete_failure_and_db_rollback_enqueue_durable_outbox_jobs(
    make_client: Callable[..., TestClient],
    db_session: Session,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = make_client()
    uid = uuid.uuid4().hex[:8]
    reg = _register_user(client, prefix="outbox_inf", org_name=f"Outbox Firm {uid}")
    ws_uuid = uuid.UUID(reg["workspace"]["workspaceId"])
    org_uuid = uuid.UUID(reg["organization"]["id"])

    from app.models.tenancy import User, Workspace

    ws = db_session.get(Workspace, ws_uuid)
    actor = db_session.get(User, uuid.UUID(reg["user"]["id"]))
    assert ws is not None and actor is not None

    storage = LocalFilesystemStorage(storage_root)

    # 1. Simulate immediate delete failure when INFECTED scan fires
    original_delete = LocalFilesystemStorage.delete
    fail_flag = {"fail": True}

    def _flaky_delete(self: LocalFilesystemStorage, key: str) -> bool:
        if fail_flag["fail"]:
            raise StorageUnavailableError(error_category="transient_s3_503")
        return original_delete(self, key)

    monkeypatch.setattr(LocalFilesystemStorage, "delete", _flaky_delete)

    inf_doc, inf_inv_id = upload_workspace_document(
        db_session,
        storage=storage,
        workspace=ws,
        actor=actor,
        raw_filename="infected-retry.pdf",
        declared_content_type="application/pdf",
        file_stream=io.BytesIO(_pdf_bytes(1024)),
        scanner=_InfectedStubScanner(),
        deletion_max_attempts=4,
    )
    assert inf_inv_id is None
    assert inf_doc.scan_status == "INFECTED"
    assert storage.exists(inf_doc.storage_key) is True

    scan_ev = db_session.scalar(
        select(AuditEvent).where(
            AuditEvent.entity_id == inf_doc.id,
            AuditEvent.event_type == "document.scanned",
        )
    )
    assert scan_ev is not None
    assert scan_ev.event_metadata["blobDeleted"] is False
    assert scan_ev.event_metadata["deletionQueued"] is True

    queued_job = db_session.scalar(
        select(DocumentDeletionJob).where(
            DocumentDeletionJob.storage_key == inf_doc.storage_key
        )
    )
    assert queued_job is not None
    assert queued_job.status == "PENDING"
    assert queued_job.reason == "INFECTED_QUARANTINE_PURGE"
    assert queued_job.last_error_category == "transient_s3_503"

    # 2. Failed processing increments attempts and uses backoff (never marked SUCCEEDED!)
    res1 = process_deletion_batch(
        db_session,
        storage=storage,
        worker_id="w1",
        base_backoff_seconds=30,
        max_backoff_seconds=120,
    )
    assert res1.claimed == 1
    assert res1.retried == 1
    assert res1.succeeded == 0
    db_session.refresh(queued_job)
    assert queued_job.status == "PENDING"
    assert queued_job.attempts == 1
    assert queued_job.next_attempt_at > datetime.now(timezone.utc)

    # Not claimed prematurely before next_attempt_at
    early = process_deletion_batch(db_session, storage=storage, worker_id="w1")
    assert early.claimed == 0

    # Recover once storage delete becomes healthy and due time arrives
    fail_flag["fail"] = False
    res2 = process_deletion_batch(
        db_session,
        storage=storage,
        worker_id="w1",
        now=queued_job.next_attempt_at + timedelta(seconds=1),
    )
    assert res2.claimed == 1
    assert res2.succeeded == 1
    db_session.refresh(queued_job)
    assert queued_job.status == "SUCCEEDED"
    assert queued_job.completed_at is not None
    assert storage.exists(inf_doc.storage_key) is False

    # 3. Exhausting max_attempts transitions to FAILED (dead-letter) and stays FAILED
    fail_flag["fail"] = True
    dead_key = build_workspace_document_storage_key(
        organization_id=org_uuid,
        workspace_id=ws_uuid,
        document_id=uuid.uuid4(),
        canonical_ext=".pdf",
    )
    storage.save_stream(storage_key=dead_key, stream=io.BytesIO(_pdf_bytes(512)))
    dead_job = enqueue_deletion_job(
        db_session,
        organization_id=org_uuid,
        workspace_id=ws_uuid,
        storage_key=dead_key,
        reason="ORPHAN_CLEANUP",
        max_attempts=2,
    )
    db_session.commit()

    process_deletion_batch(db_session, storage=storage, worker_id="w1", base_backoff_seconds=1)
    db_session.refresh(dead_job)
    assert dead_job.status == "PENDING" and dead_job.attempts == 1

    res_dead = process_deletion_batch(
        db_session,
        storage=storage,
        worker_id="w1",
        now=dead_job.next_attempt_at + timedelta(seconds=1),
    )
    assert res_dead.failed == 1
    db_session.refresh(dead_job)
    assert dead_job.status == "FAILED"
    assert dead_job.attempts == 2
    assert dead_job.completed_at is None

    # 4. Operational API endpoint respects RBAC & tenant isolation without exposing storageKey
    outbox_resp = client.get(f"/api/v1/workspaces/{ws_uuid}/documents/deletion-outbox")
    assert outbox_resp.status_code == 200, outbox_resp.text
    outbox_body = outbox_resp.json()
    assert outbox_body["summary"]["succeeded"] >= 1
    assert outbox_body["summary"]["failed"] >= 1
    assert len(outbox_body["items"]) >= 2
    assert uuid.UUID(outbox_body["items"][0]["id"])
    assert uuid.UUID(outbox_body["items"][0]["workspaceId"]) == ws_uuid
    assert "storageKey" not in outbox_resp.text
    assert str(storage_root) not in outbox_resp.text
    assert inf_doc.storage_key not in outbox_resp.text

    # Non-admin workspace role receives 403
    reviewer_client = make_client()
    rev_reg = _register_user(reviewer_client, prefix="outbox_rev", full_name="Reviewer")
    _onboard_to_workspace(
        client,
        org_id=str(org_uuid),
        workspace_id=str(ws_uuid),
        member_client=reviewer_client,
        member_email=rev_reg["user"]["email"],
        workspace_role="REVIEWER",
    )
    assert (
        reviewer_client.get(
            f"/api/v1/workspaces/{ws_uuid}/documents/deletion-outbox"
        ).status_code
        == 403
    )


def test_deletion_outbox_concurrent_workers_and_lease_reclaim(
    make_client: Callable[..., TestClient],
    db_session: Session,
    db_session_factory: sessionmaker[Session],
    storage_root: Path,
) -> None:
    client = make_client()
    uid = uuid.uuid4().hex[:8]
    reg = _register_user(client, prefix="outbox_conc", org_name=f"Conc Firm {uid}")
    org_uuid = uuid.UUID(reg["organization"]["id"])
    ws_uuid = uuid.UUID(reg["workspace"]["workspaceId"])
    storage = LocalFilesystemStorage(storage_root)

    keys: list[str] = []
    for _ in range(6):
        k = build_workspace_document_storage_key(
            organization_id=org_uuid,
            workspace_id=ws_uuid,
            document_id=uuid.uuid4(),
            canonical_ext=".pdf",
        )
        storage.save_stream(storage_key=k, stream=io.BytesIO(_pdf_bytes(512)))
        enqueue_deletion_job(
            db_session,
            organization_id=org_uuid,
            workspace_id=ws_uuid,
            storage_key=k,
            reason="ORPHAN_CLEANUP",
        )
        keys.append(k)
    db_session.commit()

    barrier = threading.Barrier(2)

    def _run_worker(worker_idx: int) -> tuple[int, int]:
        with db_session_factory() as worker_db:
            barrier.wait(timeout=10)
            res = process_deletion_batch(
                worker_db,
                storage=storage,
                worker_id=f"conc-worker-{worker_idx}",
                limit=3,
            )
            return res.claimed, res.succeeded

    with ThreadPoolExecutor(max_workers=2) as pool:
        r1 = pool.submit(_run_worker, 1)
        r2 = pool.submit(_run_worker, 2)
        c1, s1 = r1.result(timeout=15)
        c2, s2 = r2.result(timeout=15)

    # Disjoint batches of 3 claimed and succeeded cleanly across both concurrent workers
    assert c1 + c2 == 6
    assert s1 + s2 == 6
    for k in keys:
        assert storage.exists(k) is False

    # Verify stale PROCESSING lease is reclaimed after locked_until expires
    stale_key = build_workspace_document_storage_key(
        organization_id=org_uuid,
        workspace_id=ws_uuid,
        document_id=uuid.uuid4(),
        canonical_ext=".pdf",
    )
    storage.save_stream(storage_key=stale_key, stream=io.BytesIO(_pdf_bytes(512)))
    stale_job = enqueue_deletion_job(
        db_session,
        organization_id=org_uuid,
        workspace_id=ws_uuid,
        storage_key=stale_key,
        reason="UPLOAD_ROLLBACK_CLEANUP",
    )
    stale_job.status = "PROCESSING"
    stale_job.locked_by = "crashed-worker"
    stale_job.locked_until = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.commit()

    reclaim_res = process_deletion_batch(db_session, storage=storage, worker_id="healthy-worker")
    assert reclaim_res.claimed == 1
    assert reclaim_res.succeeded == 1
    assert storage.exists(stale_key) is False


def test_orphan_reconciliation_dry_run_cleanup_protections_and_db_failure_abort(
    make_client: Callable[..., TestClient],
    db_session: Session,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = make_client()
    uid = uuid.uuid4().hex[:8]
    reg_a = _register_user(client, prefix="rec_a", org_name=f"Rec Firm A {uid}")
    org_a = uuid.UUID(reg_a["organization"]["id"])
    ws_a = uuid.UUID(reg_a["workspace"]["workspaceId"])

    client_b = make_client()
    reg_b = _register_user(client_b, prefix="rec_b", org_name=f"Rec Firm B {uid}")
    org_b = uuid.UUID(reg_b["organization"]["id"])
    ws_b = uuid.UUID(reg_b["workspace"]["workspaceId"])

    storage = LocalFilesystemStorage(storage_root)

    # 1. Valid CLEAN document in ws_a
    clean_resp = client.post(
        f"/api/v1/workspaces/{ws_a}/documents",
        headers=_csrf_headers(client),
        files={"file": ("valid_clean.pdf", _pdf_bytes(1024), "application/pdf")},
    )
    assert clean_resp.status_code == 201
    clean_doc = db_session.get(Document, uuid.UUID(clean_resp.json()["document"]["id"]))
    assert clean_doc is not None
    clean_doc.scan_status = "CLEAN"

    # 2. Document whose storage file went missing (Category B detection)
    missing_resp = client.post(
        f"/api/v1/workspaces/{ws_a}/documents",
        headers=_csrf_headers(client),
        files={"file": ("missing_blob.pdf", _pdf_bytes(1024), "application/pdf")},
    )
    assert missing_resp.status_code == 201
    missing_doc = db_session.get(Document, uuid.UUID(missing_resp.json()["document"]["id"]))
    assert missing_doc is not None
    missing_doc.scan_status = "CLEAN"
    storage.delete(missing_doc.storage_key)

    # 3. INFECTED document whose binary was purged (must NOT be flagged as missing!)
    inf_resp = client.post(
        f"/api/v1/workspaces/{ws_a}/documents",
        headers=_csrf_headers(client),
        files={"file": ("infected_ok.pdf", _pdf_bytes(1024), "application/pdf")},
    )
    assert inf_resp.status_code == 201
    inf_doc = db_session.get(Document, uuid.UUID(inf_resp.json()["document"]["id"]))
    assert inf_doc is not None
    inf_doc.scan_status = "INFECTED"
    storage.delete(inf_doc.storage_key)

    # 4. PENDING scan document in ws_a (protected)
    pending_resp = client.post(
        f"/api/v1/workspaces/{ws_a}/documents",
        headers=_csrf_headers(client),
        files={"file": ("pending_scan.pdf", _pdf_bytes(1024), "application/pdf")},
    )
    assert pending_resp.status_code == 201
    pending_doc = db_session.get(Document, uuid.UUID(pending_resp.json()["document"]["id"]))
    assert pending_doc is not None

    # 5. Old orphan in ws_a, fresh orphan within grace period in ws_a, outbox-protected orphan in ws_a, and old orphan in ws_b
    old_orphan_a = build_workspace_document_storage_key(
        organization_id=org_a, workspace_id=ws_a, document_id=uuid.uuid4(), canonical_ext=".pdf"
    )
    young_orphan_a = build_workspace_document_storage_key(
        organization_id=org_a, workspace_id=ws_a, document_id=uuid.uuid4(), canonical_ext=".pdf"
    )
    outbox_protected_a = build_workspace_document_storage_key(
        organization_id=org_a, workspace_id=ws_a, document_id=uuid.uuid4(), canonical_ext=".pdf"
    )
    old_orphan_b = build_workspace_document_storage_key(
        organization_id=org_b, workspace_id=ws_b, document_id=uuid.uuid4(), canonical_ext=".pdf"
    )
    for k in (old_orphan_a, young_orphan_a, outbox_protected_a, old_orphan_b):
        storage.save_stream(storage_key=k, stream=io.BytesIO(_pdf_bytes(512)))

    enqueue_deletion_job(
        db_session,
        organization_id=org_a,
        workspace_id=ws_a,
        storage_key=outbox_protected_a,
        reason="UPLOAD_ROLLBACK_CLEANUP",
    )
    db_session.commit()

    # Backdate clean_doc, missing_doc, inf_doc, and old orphans beyond grace period (3600s); keep young_orphan_a fresh
    future_now = datetime.now(timezone.utc) + timedelta(seconds=7200)
    young_path = storage_root / young_orphan_a
    young_ts = (future_now - timedelta(seconds=60)).timestamp()
    os.utime(young_path, (young_ts, young_ts))

    # 6. Transient DB failure MUST abort reconciliation cleanly with zero deletions
    original_execute = db_session.execute

    def _failing_execute(*args: object, **kwargs: object) -> object:
        raise OperationalError("SELECT documents", {}, Exception("db unreachable"))

    monkeypatch.setattr(db_session, "execute", _failing_execute)
    with pytest.raises(ReconciliationAbortedError):
        reconcile_document_storage(
            db_session,
            storage=storage,
            mode="cleanup",
            min_age_seconds=3600,
            organization_id=org_a,
            workspace_id=ws_a,
            now=future_now,
        )
    monkeypatch.setattr(db_session, "execute", original_execute)
    assert storage.exists(old_orphan_a) is True

    # 7. Default dry_run detects orphans + missing objects without deleting anything
    dry_report = reconcile_document_storage(
        db_session,
        storage=storage,
        min_age_seconds=3600,
        organization_id=org_a,
        workspace_id=ws_a,
        now=future_now,
    )
    assert dry_report.mode == "dry_run"
    assert dry_report.orphan_storage_count == 1
    assert dry_report.deleted_orphan_count == 0
    assert dry_report.skipped_within_grace_period_count == 1
    assert dry_report.protected_pending_scan_count == 1
    assert dry_report.protected_pending_deletion_count == 1
    assert dry_report.missing_document_ids == (missing_doc.id,)
    assert storage.exists(old_orphan_a) is True

    # 8. Cleanup scoped to ws_a deletes ONLY old_orphan_a (leaving young_orphan_a, outbox_protected_a, valid docs, and ws_b untouched!)
    clean_report = reconcile_document_storage(
        db_session,
        storage=storage,
        mode="cleanup",
        min_age_seconds=3600,
        organization_id=org_a,
        workspace_id=ws_a,
        now=future_now,
    )
    assert clean_report.deleted_orphan_count == 1
    assert storage.exists(old_orphan_a) is False
    assert storage.exists(young_orphan_a) is True
    assert storage.exists(outbox_protected_a) is True
    assert storage.exists(clean_doc.storage_key) is True
    assert storage.exists(pending_doc.storage_key) is True
    assert storage.exists(old_orphan_b) is True  # Tenant isolation preserved!
    assert db_session.get(Document, missing_doc.id) is not None  # DB row never deleted!

    # 9. Repeated cleanup run is idempotent
    repeat_report = reconcile_document_storage(
        db_session,
        storage=storage,
        mode="cleanup",
        min_age_seconds=3600,
        organization_id=org_a,
        workspace_id=ws_a,
        now=future_now,
    )
    assert repeat_report.orphan_storage_count == 0
    assert repeat_report.deleted_orphan_count == 0


def test_maintenance_cli_commands_produce_sanitized_json(
    pg_test_url: str,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", pg_test_url)
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("DOCUMENT_STORAGE_BACKEND", "local")
    monkeypatch.setenv("DOCUMENT_STORAGE_ROOT", str(storage_root))
    get_settings.cache_clear()

    try:
        rc1 = maintenance_main(["reconcile-storage", "--mode", "dry-run"])
        assert rc1 == 0
        out1 = json.loads(capsys.readouterr().out)
        assert out1["command"] == "reconcile-storage"
        assert out1["mode"] == "dry_run"
        assert out1["storageBackend"] == "local"
        assert str(storage_root) not in json.dumps(out1)

        rc2 = maintenance_main(["process-deletions", "--limit", "10"])
        assert rc2 == 0
        out2 = json.loads(capsys.readouterr().out)
        assert out2["command"] == "process-deletions"

        rc3 = maintenance_main(["deletion-status", "--limit", "10"])
        assert rc3 == 0
        out3 = json.loads(capsys.readouterr().out)
        assert out3["command"] == "deletion-status"
        assert "storageKey" not in json.dumps(out3)
    finally:
        get_settings.cache_clear()


def test_s3_adapter_end_to_end_upload_clean_stream_and_rollback_outbox(
    pg_settings: Settings,
    db_session: Session,
    reset_rate_limit_buckets: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_client = MockS3Client(expected_bucket="e2e-private-bucket")
    s3_storage = S3DocumentStorage(
        bucket="e2e-private-bucket",
        region="ap-south-1",
        server_side_encryption="AES256",
        client=mock_client,
    )

    s3_settings = pg_settings.model_copy(
        update={
            "document_scanner_mode": "dev_stub_clean",
        }
    )
    get_settings.cache_clear()
    app = create_app(s3_settings)
    app.dependency_overrides[get_document_storage] = lambda: s3_storage

    uid = uuid.uuid4().hex[:8]
    sample_pdf = _pdf_bytes(90_000)

    try:
        with TestClient(app) as client:
            reg = _register_user(client, prefix="s3_e2e", org_name=f"S3 E2E Firm {uid}")
            ws_id = reg["workspace"]["workspaceId"]
            ws_uuid = uuid.UUID(ws_id)

            up_resp = client.post(
                f"/api/v1/workspaces/{ws_id}/documents",
                headers=_csrf_headers(client),
                files={"file": ("s3-invoice.pdf", sample_pdf, "application/pdf")},
            )
            assert up_resp.status_code == 201, up_resp.text
            doc_id = uuid.UUID(up_resp.json()["document"]["id"])
            assert up_resp.json()["document"]["scanStatus"] == "CLEAN"

            stream_resp = client.get(
                f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/content"
            )
            assert stream_resp.status_code == 200
            assert stream_resp.content == sample_pdf

            # Verify DB-rollback cleanup failure enqueues UPLOAD_ROLLBACK_CLEANUP into outbox
            from app.models.tenancy import User, Workspace

            ws = db_session.get(Workspace, ws_uuid)
            actor = db_session.get(User, uuid.UUID(reg["user"]["id"]))
            assert ws is not None and actor is not None

            def _boom_commit() -> None:
                raise OperationalError("COMMIT", {}, Exception("transient commit failure"))

            mock_client.fail_delete = FakeS3ClientError(code="InternalError", status_code=500)
            monkeypatch.setattr(db_session, "commit", _boom_commit)
            with pytest.raises(OperationalError):
                upload_workspace_document(
                    db_session,
                    storage=s3_storage,
                    workspace=ws,
                    actor=actor,
                    raw_filename="rollback.pdf",
                    declared_content_type="application/pdf",
                    file_stream=io.BytesIO(_pdf_bytes(1024)),
                    scanner=None,
                )
            monkeypatch.undo()
            mock_client.fail_delete = None

            rollback_job = db_session.scalar(
                select(DocumentDeletionJob).where(
                    DocumentDeletionJob.workspace_id == ws_uuid,
                    DocumentDeletionJob.reason == "UPLOAD_ROLLBACK_CLEANUP",
                    DocumentDeletionJob.document_id.is_(None),
                )
            )
            assert rollback_job is not None
            assert rollback_job.status == "PENDING"
            assert s3_storage.exists(rollback_job.storage_key) is True

            batch = process_deletion_batch(db_session, storage=s3_storage, worker_id="s3-worker")
            assert batch.succeeded == 1
            assert s3_storage.exists(rollback_job.storage_key) is False
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_auth_rate_limit_bucket_isolation_and_real_429_enforcement(
    pg_settings: Settings,
    pg_test_url: str,
    make_client: Callable[..., TestClient],
    db_session: Session,
) -> None:
    """Ensure rate-limit isolation clears leftover buckets without disabling real PostgreSQL 429 enforcement."""
    from app.services.rate_limit_service import _hash_identifier, check_and_increment_bucket

    client = make_client()
    uid = uuid.uuid4().hex[:8]
    bucket_key = f"register:ip:{_hash_identifier('testclient')}"
    for _ in range(pg_settings.register_rate_limit_max_attempts):
        check_and_increment_bucket(
            db_session,
            bucket_key=bucket_key,
            max_attempts=pg_settings.register_rate_limit_max_attempts,
            window_seconds=pg_settings.rate_limit_window_seconds,
        )

    limited_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"rl-blocked-{uid}@example.invalid",
            "password": "StrongPractice!2026",
            "fullName": "Rate Limited User",
            "organizationName": f"Rate Limited Org {uid}",
            "firmType": "Chartered Accountancy Practice",
        },
    )
    assert limited_resp.status_code == 429, limited_resp.text
    assert limited_resp.json()["error"]["code"] == "RATE_LIMITED"
    assert int(limited_resp.headers["Retry-After"]) >= 1

    # Clearing buckets simulates test-boundary fixture isolation and restores clean registration.
    _clear_rate_limit_buckets(pg_test_url)
    ok_reg = _register_user(client, prefix="rl_isolated", org_name=f"Isolated Org {uid}")
    assert ok_reg["workspace"]["workspaceId"]

from __future__ import annotations

import socket
import threading
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.v1.documents import get_document_scanner, get_document_storage
from app.db.session import get_db
from app.services.scanner_service import ClamAVDocumentScanner, DocumentScanResult
from app.services.storage_service import LocalFilesystemStorage, S3DocumentStorage, StorageUnavailableError


class _HealthySession:
    def execute(self, statement: Any) -> int:
        return 1


class _BrokenSession:
    def execute(self, statement: Any) -> Any:
        raise OperationalError(
            "SELECT 1",
            {},
            Exception("FATAL: password authentication failed for supersecret_pass"),
        )


class _HealthyScanner:
    def ping(self, timeout_seconds: float | None = None) -> bool:
        return True

    def scan_stream(self, chunks: Any) -> DocumentScanResult:
        return DocumentScanResult(
            verdict="CLEAN",
            scanner_engine="clamav",
            outcome_category="clean",
        )


class _UnreachableScanner:
    def ping(self, timeout_seconds: float | None = None) -> bool:
        return False

    def scan_stream(self, chunks: Any) -> DocumentScanResult:
        return DocumentScanResult(
            verdict="FAILED",
            scanner_engine="clamav",
            outcome_category="scanner_unavailable",
        )


class _FakeS3HeadClient:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.called_buckets: list[str] = []

    def head_bucket(self, *, Bucket: str) -> dict[str, Any]:
        self.called_buckets.append(Bucket)
        if self.should_fail:
            raise RuntimeError("NoSuchBucket for secret-prod-bucket-internal")
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}


def test_health_endpoint_returns_liveness_payload(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "norus-billwise-api",
        "environment": "test",
    }
    assert "X-Request-ID" in response.headers


def test_ready_endpoint_returns_200_when_all_dependencies_healthy(
    client: TestClient,
    tmp_path: Path,
) -> None:
    client.app.dependency_overrides[get_db] = lambda: _HealthySession()
    client.app.dependency_overrides[get_document_scanner] = lambda: _HealthyScanner()
    client.app.dependency_overrides[get_document_storage] = (
        lambda: LocalFilesystemStorage(tmp_path / "docs")
    )

    response = client.get("/api/v1/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "database": "connected",
        "scanner": "connected",
        "storage": "accessible",
        "detail": None,
    }


def test_ready_endpoint_returns_200_with_s3_head_bucket_without_writing_objects(
    client: TestClient,
) -> None:
    fake_s3 = _FakeS3HeadClient(should_fail=False)
    s3_storage = S3DocumentStorage(
        bucket="norus-private-bucket-name",
        region="ap-south-1",
        client=fake_s3,
    )
    client.app.dependency_overrides[get_db] = lambda: _HealthySession()
    client.app.dependency_overrides[get_document_scanner] = lambda: _HealthyScanner()
    client.app.dependency_overrides[get_document_storage] = lambda: s3_storage

    response = client.get("/api/v1/ready")

    assert response.status_code == 200
    assert fake_s3.called_buckets == ["norus-private-bucket-name"]
    assert "norus-private-bucket-name" not in response.text


def test_ready_endpoint_returns_503_when_database_unreachable_without_leaking_credentials(
    client: TestClient,
    tmp_path: Path,
) -> None:
    client.app.dependency_overrides[get_db] = lambda: _BrokenSession()
    client.app.dependency_overrides[get_document_scanner] = lambda: _HealthyScanner()
    client.app.dependency_overrides[get_document_storage] = (
        lambda: LocalFilesystemStorage(tmp_path / "docs")
    )

    response = client.get("/api/v1/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["database"] == "unreachable"
    assert body["scanner"] == "connected"
    assert body["storage"] == "accessible"
    assert "Database readiness check failed." in (body["detail"] or "")
    raw_text = response.text
    assert "supersecret_pass" not in raw_text
    assert "password authentication failed" not in raw_text


def test_ready_endpoint_returns_503_when_scanner_unreachable(
    client: TestClient,
    tmp_path: Path,
) -> None:
    client.app.dependency_overrides[get_db] = lambda: _HealthySession()
    client.app.dependency_overrides[get_document_scanner] = lambda: _UnreachableScanner()
    client.app.dependency_overrides[get_document_storage] = (
        lambda: LocalFilesystemStorage(tmp_path / "docs")
    )

    response = client.get("/api/v1/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["database"] == "connected"
    assert body["scanner"] == "unreachable"
    assert body["storage"] == "accessible"
    assert "127.0.0.1" not in response.text
    assert "3310" not in response.text


def test_ready_endpoint_returns_503_when_storage_unreachable_without_leaking_bucket_or_path(
    client: TestClient,
) -> None:
    fake_s3 = _FakeS3HeadClient(should_fail=True)
    s3_storage = S3DocumentStorage(
        bucket="secret-prod-bucket-internal",
        region="ap-south-1",
        client=fake_s3,
    )
    client.app.dependency_overrides[get_db] = lambda: _HealthySession()
    client.app.dependency_overrides[get_document_scanner] = lambda: _HealthyScanner()
    client.app.dependency_overrides[get_document_storage] = lambda: s3_storage

    response = client.get("/api/v1/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["storage"] == "unreachable"
    assert "secret-prod-bucket-internal" not in response.text
    assert "NoSuchBucket" not in response.text


def test_local_filesystem_check_ready_rejects_unwritable_root_without_writing_files(
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "readonly-docs"
    storage_root.mkdir()
    adapter = LocalFilesystemStorage(storage_root)
    adapter.check_ready()
    assert list(storage_root.iterdir()) == []

    # File in place of directory must fail safely with StorageUnavailableError
    bad_file = tmp_path / "not-a-dir"
    bad_file.write_text("x", encoding="utf-8")
    broken_adapter = LocalFilesystemStorage(bad_file)
    try:
        broken_adapter.check_ready()
        raise AssertionError("Expected StorageUnavailableError for file storage root.")
    except StorageUnavailableError as exc:
        assert "not-a-dir" not in exc.message


def test_clamav_scanner_ping_verifies_exact_pong_response() -> None:
    received_commands: list[bytes] = []

    def _run_mock_clamd(server_sock: socket.socket, reply: bytes) -> None:
        conn, _ = server_sock.accept()
        with conn:
            data = conn.recv(64)
            received_commands.append(data)
            conn.sendall(reply)

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    thread = threading.Thread(target=_run_mock_clamd, args=(server, b"PONG\0"), daemon=True)
    thread.start()

    try:
        scanner = ClamAVDocumentScanner(host="127.0.0.1", port=port, timeout_seconds=2.0)
        assert scanner.ping() is True
        assert received_commands == [b"zPING\0"]
    finally:
        server.close()

    # Malformed reply fails closed
    bad_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    bad_server.bind(("127.0.0.1", 0))
    bad_server.listen(1)
    bad_port = bad_server.getsockname()[1]
    bad_thread = threading.Thread(target=_run_mock_clamd, args=(bad_server, b"UNKNOWN\0"), daemon=True)
    bad_thread.start()
    try:
        bad_scanner = ClamAVDocumentScanner(host="127.0.0.1", port=bad_port, timeout_seconds=2.0)
        assert bad_scanner.ping() is False
    finally:
        bad_server.close()

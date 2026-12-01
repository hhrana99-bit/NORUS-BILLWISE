from __future__ import annotations

import hashlib
import logging
import os
import posixpath
import re
import tempfile
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Literal, Protocol

from fastapi import status

from app.core.errors import AppError

if TYPE_CHECKING:
    from app.core.config import Settings

logger = logging.getLogger(__name__)

MAX_DOCUMENT_BYTES = 15 * 1024 * 1024  # 15 MB (15,728,640 bytes)
MAX_MULTIPART_OVERHEAD_BYTES = 1 * 1024 * 1024  # 1 MiB (1,048,576 bytes) for multipart boundaries/fields
MAX_DOCUMENT_UPLOAD_REQUEST_BYTES = (
    MAX_DOCUMENT_BYTES + MAX_MULTIPART_OVERHEAD_BYTES
)  # 16 MiB (16,777,216 bytes) total HTTP request-body cap enforced before multipart parsing
STREAM_CHUNK_SIZE = 65_536  # 64 KB bounded streaming chunks
MAGIC_HEADER_PEEK_BYTES = 16

_SAFE_FILENAME_CHARS_RE = re.compile(r"[^A-Za-z0-9._ -]+")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_TEMP_PART_FILE_RE = re.compile(r"^\.upload_.*\.part$")
_S3_NOT_FOUND_CODES = frozenset({"NoSuchKey", "NotFound", "404"})


class StorageUnavailableError(AppError):
    """Safe storage-backend failure error that never leaks buckets, keys, or filesystem paths."""

    def __init__(
        self,
        *,
        error_category: str = "storage_unavailable",
        message: str = "Document storage service is temporarily unavailable.",
    ) -> None:
        self.error_category = error_category
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="STORAGE_UNAVAILABLE",
            message=message,
        )


@dataclass(frozen=True)
class DocumentFormatSpec:
    format_name: str
    canonical_ext: str
    canonical_mime: str
    allowed_extensions: frozenset[str]
    allowed_mimes: frozenset[str]


_FORMAT_PDF = DocumentFormatSpec(
    format_name="PDF",
    canonical_ext=".pdf",
    canonical_mime="application/pdf",
    allowed_extensions=frozenset({".pdf"}),
    allowed_mimes=frozenset({"application/pdf"}),
)
_FORMAT_PNG = DocumentFormatSpec(
    format_name="PNG",
    canonical_ext=".png",
    canonical_mime="image/png",
    allowed_extensions=frozenset({".png"}),
    allowed_mimes=frozenset({"image/png"}),
)
_FORMAT_JPEG = DocumentFormatSpec(
    format_name="JPEG",
    canonical_ext=".jpg",
    canonical_mime="image/jpeg",
    allowed_extensions=frozenset({".jpg", ".jpeg"}),
    allowed_mimes=frozenset({"image/jpeg", "image/jpg"}),
)
_FORMAT_WEBP = DocumentFormatSpec(
    format_name="WEBP",
    canonical_ext=".webp",
    canonical_mime="image/webp",
    allowed_extensions=frozenset({".webp"}),
    allowed_mimes=frozenset({"image/webp"}),
)

_SUPPORTED_FORMATS: tuple[DocumentFormatSpec, ...] = (
    _FORMAT_PDF,
    _FORMAT_PNG,
    _FORMAT_JPEG,
    _FORMAT_WEBP,
)

_EXT_TO_FORMAT: dict[str, DocumentFormatSpec] = {
    ext: spec for spec in _SUPPORTED_FORMATS for ext in spec.allowed_extensions
}


@dataclass(frozen=True)
class StoredDocumentObject:
    storage_key: str
    byte_size: int
    sha256_checksum: str


@dataclass(frozen=True)
class StoredObjectInfo:
    storage_key: str
    byte_size: int
    last_modified: datetime


class DocumentStorage(Protocol):
    """Pluggable storage interface for invoice documents (local filesystem or S3-compatible object store)."""

    def save_stream(
        self,
        *,
        storage_key: str,
        stream: BinaryIO,
        max_bytes: int = MAX_DOCUMENT_BYTES,
        chunk_size: int = STREAM_CHUNK_SIZE,
        header_validator: Callable[[bytes], None] | None = None,
    ) -> StoredDocumentObject:
        ...

    def open_stream(
        self,
        storage_key: str,
        *,
        chunk_size: int = STREAM_CHUNK_SIZE,
    ) -> Iterator[bytes]:
        ...

    def delete(self, storage_key: str) -> bool:
        ...

    def exists(self, storage_key: str) -> bool:
        ...

    def head_object(self, storage_key: str) -> StoredObjectInfo | None:
        ...

    def list_objects(self, *, prefix: str | None = None) -> Iterator[StoredObjectInfo]:
        ...

    def check_ready(self) -> None:
        ...


def sanitize_original_filename(
    raw_filename: str | None, *, fallback_ext: str = ""
) -> str:
    """Extract a safe, single-component ASCII filename metadata string (<= 255 chars)."""
    candidate = (raw_filename or "").replace("\x00", "")
    # Strip both POSIX and Windows path prefixes without trusting client paths
    candidate = candidate.replace("\\", "/").split("/")[-1]
    candidate = _CONTROL_CHARS_RE.sub("", candidate).strip()
    candidate = _SAFE_FILENAME_CHARS_RE.sub("_", candidate)
    candidate = " ".join(candidate.split()).lstrip(".")
    candidate = candidate.strip(" ._")

    if not candidate:
        return f"document{fallback_ext}"

    if len(candidate) > 255:
        stem, dot, ext = candidate.rpartition(".")
        if dot and ext and len(ext) <= 16:
            max_stem_len = max(1, 255 - 1 - len(ext))
            candidate = f"{stem[:max_stem_len]}.{ext}"
        else:
            candidate = candidate[:255]
    return candidate


def _extract_raw_extension(raw_filename: str | None) -> str:
    if not raw_filename:
        return ""
    cleaned = raw_filename.replace("\x00", "").replace("\\", "/").split("/")[-1].strip()
    _, ext = posixpath.splitext(cleaned)
    return ext.lower()


def validate_declared_upload_type(
    *,
    raw_filename: str | None,
    declared_content_type: str | None,
) -> tuple[DocumentFormatSpec, str]:
    """Validate extension and declared MIME consistency before streaming to storage."""
    ext = _extract_raw_extension(raw_filename)
    expected_spec = _EXT_TO_FORMAT.get(ext)
    if expected_spec is None:
        raise AppError(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            code="UNSUPPORTED_MEDIA_TYPE",
            message="Only PDF, PNG, JPEG, and WEBP invoice documents are supported.",
        )

    normalized_mime = (
        (declared_content_type or "").split(";")[0].strip().lower()
    )
    if normalized_mime not in expected_spec.allowed_mimes:
        raise AppError(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            code="UNSUPPORTED_MEDIA_TYPE",
            message="Declared file Content-Type does not match an allowed PDF, PNG, JPEG, or WEBP document.",
        )

    safe_filename = sanitize_original_filename(
        raw_filename, fallback_ext=expected_spec.canonical_ext
    )
    return expected_spec, safe_filename


def detect_magic_format(header_bytes: bytes) -> DocumentFormatSpec | None:
    """Identify supported document type strictly from binary magic-byte signatures."""
    if header_bytes.startswith(b"%PDF-"):
        return _FORMAT_PDF
    if header_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return _FORMAT_PNG
    if header_bytes.startswith(b"\xff\xd8\xff"):
        return _FORMAT_JPEG
    if (
        len(header_bytes) >= 12
        and header_bytes[:4] == b"RIFF"
        and header_bytes[8:12] == b"WEBP"
    ):
        return _FORMAT_WEBP
    return None


def verify_magic_bytes_match_format(
    header_bytes: bytes, expected_spec: DocumentFormatSpec
) -> None:
    """Verify binary magic signature matches the declared extension and MIME type."""
    detected = detect_magic_format(header_bytes)
    if detected is None or detected.format_name != expected_spec.format_name:
        raise AppError(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            code="UNSUPPORTED_MEDIA_TYPE",
            message="File signature does not match the declared PDF, PNG, JPEG, or WEBP format.",
        )


def validate_storage_key(storage_key: str) -> str:
    """Ensure a document storage key is relative, normalized, and traversal-free."""
    if not storage_key or "\x00" in storage_key:
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="STORAGE_PATH_INVALID",
            message="Invalid document storage key.",
        )
    if (
        "\\" in storage_key
        or storage_key.startswith("/")
        or _WINDOWS_DRIVE_RE.match(storage_key)
    ):
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="STORAGE_PATH_INVALID",
            message="Invalid document storage key.",
        )

    segments = storage_key.split("/")
    if any(seg in {"", ".", ".."} for seg in segments):
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="STORAGE_PATH_INVALID",
            message="Invalid document storage key.",
        )
    return storage_key


def validate_storage_prefix(prefix: str | None) -> str | None:
    """Validate an optional logical storage key prefix (e.g. 'orgs/<org_id>/workspaces/<ws_id>')."""
    if prefix is None:
        return None
    cleaned = prefix.strip().rstrip("/")
    if not cleaned:
        return None
    validate_storage_key(cleaned)
    return cleaned


def build_workspace_document_storage_key(
    *,
    organization_id: uuid.UUID,
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    canonical_ext: str,
) -> str:
    """Generate a server-controlled UUID storage key free of any client-supplied path data."""
    if canonical_ext not in _EXT_TO_FORMAT:
        raise ValueError("Unsupported canonical document extension.")
    return f"orgs/{organization_id}/workspaces/{workspace_id}/{document_id}{canonical_ext}"


def build_workspace_storage_prefix(
    *,
    organization_id: uuid.UUID,
    workspace_id: uuid.UUID | None = None,
) -> str:
    """Build a canonical tenant-scoped prefix for reconciliation or listing."""
    if workspace_id is not None:
        return f"orgs/{organization_id}/workspaces/{workspace_id}"
    return f"orgs/{organization_id}"


def _read_stream_header_and_validate(
    *,
    stream: BinaryIO,
    max_bytes: int,
    chunk_size: int,
    header_validator: Callable[[bytes], None] | None,
) -> tuple[list[bytes], int]:
    """Read initial <= chunk_size chunks up to MAGIC_HEADER_PEEK_BYTES and validate before persisting."""
    if chunk_size < 1 or chunk_size > STREAM_CHUNK_SIZE:
        raise ValueError(
            f"chunk_size must be between 1 and {STREAM_CHUNK_SIZE} bytes."
        )
    if max_bytes < 1 or max_bytes > MAX_DOCUMENT_BYTES:
        raise ValueError(
            f"max_bytes must be between 1 and {MAX_DOCUMENT_BYTES} bytes."
        )

    first_chunk = stream.read(chunk_size)
    if not first_chunk:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="EMPTY_FILE",
            message="Uploaded document file cannot be empty.",
        )

    initial_chunks: list[bytes] = [first_chunk]
    total_bytes = len(first_chunk)
    if total_bytes > max_bytes:
        raise AppError(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            code="FILE_TOO_LARGE",
            message="Uploaded document exceeds the 15 MB maximum file size.",
        )

    while total_bytes < MAGIC_HEADER_PEEK_BYTES:
        more = stream.read(chunk_size)
        if not more:
            break
        total_bytes += len(more)
        if total_bytes > max_bytes:
            raise AppError(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                code="FILE_TOO_LARGE",
                message="Uploaded document exceeds the 15 MB maximum file size.",
            )
        initial_chunks.append(more)

    header_sample = b"".join(initial_chunks)[:MAGIC_HEADER_PEEK_BYTES]
    if header_validator is not None:
        header_validator(header_sample)

    return initial_chunks, total_bytes


def _to_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _extract_client_error_info(exc: Exception) -> tuple[str | None, int | None]:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return None, None
    err = response.get("Error")
    code = str(err.get("Code")) if isinstance(err, dict) and err.get("Code") is not None else None
    meta = response.get("ResponseMetadata")
    raw_status = meta.get("HTTPStatusCode") if isinstance(meta, dict) else None
    http_status = int(raw_status) if isinstance(raw_status, int) else None
    return code, http_status


def _is_s3_not_found(exc: Exception) -> bool:
    code, http_status = _extract_client_error_info(exc)
    return http_status == 404 or (code is not None and code in _S3_NOT_FOUND_CODES)


def _classify_s3_error(exc: Exception) -> str:
    code, http_status = _extract_client_error_info(exc)
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
        return "storage_timeout"
    if code in {"AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"} or http_status in {401, 403}:
        return "storage_auth_error"
    if code == "NoSuchBucket":
        return "storage_bucket_missing"
    if http_status is not None and 500 <= http_status < 600:
        return "storage_upstream_5xx"
    return "storage_unavailable"


class LocalFilesystemStorage:
    """Local filesystem DocumentStorage adapter with strict canonical root containment."""

    def __init__(self, root_dir: str | Path) -> None:
        raw_root = str(root_dir).strip()
        if not raw_root:
            raise ValueError("Document storage root cannot be blank.")
        self._root = Path(raw_root).resolve()

    @property
    def root(self) -> Path:
        return self._root

    def _resolve_safe_path(self, storage_key: str) -> Path:
        validate_storage_key(storage_key)
        candidate = (self._root / storage_key).resolve()
        if candidate == self._root or not candidate.is_relative_to(self._root):
            raise AppError(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                code="STORAGE_PATH_INVALID",
                message="Invalid document storage key.",
            )
        return candidate

    def save_stream(
        self,
        *,
        storage_key: str,
        stream: BinaryIO,
        max_bytes: int = MAX_DOCUMENT_BYTES,
        chunk_size: int = STREAM_CHUNK_SIZE,
        header_validator: Callable[[bytes], None] | None = None,
    ) -> StoredDocumentObject:
        target_path = self._resolve_safe_path(storage_key)
        initial_chunks, total_bytes = _read_stream_header_and_validate(
            stream=stream,
            max_bytes=max_bytes,
            chunk_size=chunk_size,
            header_validator=header_validator,
        )

        target_path.parent.mkdir(parents=True, exist_ok=True)
        # Re-verify directory containment after creation in case of pre-existing symlink
        if not target_path.parent.resolve().is_relative_to(self._root):
            raise AppError(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                code="STORAGE_PATH_INVALID",
                message="Invalid document storage key.",
            )

        sha256 = hashlib.sha256()
        tmp_path: Path | None = None
        try:
            fd, raw_tmp = tempfile.mkstemp(
                prefix=".upload_",
                suffix=".part",
                dir=str(target_path.parent),
            )
            tmp_path = Path(raw_tmp)
            with os.fdopen(fd, "wb") as out_fp:
                for initial_part in initial_chunks:
                    sha256.update(initial_part)
                    out_fp.write(initial_part)
                initial_chunks.clear()

                while True:
                    chunk = stream.read(chunk_size)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise AppError(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            code="FILE_TOO_LARGE",
                            message="Uploaded document exceeds the 15 MB maximum file size.",
                        )
                    sha256.update(chunk)
                    out_fp.write(chunk)

                out_fp.flush()
                os.fsync(out_fp.fileno())

            os.replace(tmp_path, target_path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

        return StoredDocumentObject(
            storage_key=storage_key,
            byte_size=total_bytes,
            sha256_checksum=sha256.hexdigest(),
        )

    def open_stream(
        self,
        storage_key: str,
        *,
        chunk_size: int = STREAM_CHUNK_SIZE,
    ) -> Iterator[bytes]:
        if chunk_size < 1 or chunk_size > STREAM_CHUNK_SIZE:
            raise ValueError(
                f"chunk_size must be between 1 and {STREAM_CHUNK_SIZE} bytes."
            )

        target_path = self._resolve_safe_path(storage_key)
        if not target_path.is_file():
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="DOCUMENT_CONTENT_NOT_FOUND",
                message="Document content is not available.",
            )

        def _chunk_generator() -> Iterator[bytes]:
            with target_path.open("rb") as in_fp:
                while True:
                    chunk = in_fp.read(chunk_size)
                    if not chunk:
                        break
                    yield chunk

        return _chunk_generator()

    def delete(self, storage_key: str) -> bool:
        target_path = self._resolve_safe_path(storage_key)
        try:
            target_path.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            logger.warning(
                "Local filesystem delete failed: type=%s",
                type(exc).__name__,
            )
            raise StorageUnavailableError(error_category="local_io_error") from exc

    def head_object(self, storage_key: str) -> StoredObjectInfo | None:
        target_path = self._resolve_safe_path(storage_key)
        try:
            stat_res = target_path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            logger.warning(
                "Local filesystem stat failed: type=%s",
                type(exc).__name__,
            )
            raise StorageUnavailableError(error_category="local_io_error") from exc

        if not target_path.is_file():
            return None
        return StoredObjectInfo(
            storage_key=storage_key,
            byte_size=stat_res.st_size,
            last_modified=datetime.fromtimestamp(stat_res.st_mtime, tz=timezone.utc),
        )

    def exists(self, storage_key: str) -> bool:
        return self.head_object(storage_key) is not None

    def list_objects(self, *, prefix: str | None = None) -> Iterator[StoredObjectInfo]:
        clean_prefix = validate_storage_prefix(prefix)
        if not self._root.exists():
            return

        search_root = self._root
        if clean_prefix is not None:
            candidate_prefix = (self._root / clean_prefix).resolve()
            if not candidate_prefix.is_relative_to(self._root):
                raise AppError(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    code="STORAGE_PATH_INVALID",
                    message="Invalid document storage key.",
                )
            if candidate_prefix.is_file():
                stat_res = candidate_prefix.stat()
                yield StoredObjectInfo(
                    storage_key=clean_prefix,
                    byte_size=stat_res.st_size,
                    last_modified=datetime.fromtimestamp(stat_res.st_mtime, tz=timezone.utc),
                )
                return
            if not candidate_prefix.exists():
                return
            search_root = candidate_prefix

        for dirpath, dirnames, filenames in os.walk(search_root, followlinks=False):
            current_dir = Path(dirpath)
            # Filter out symlinks so traversal never escapes the root directory
            safe_dirs: list[str] = []
            for dname in sorted(dirnames):
                child_dir = current_dir / dname
                if child_dir.is_symlink():
                    continue
                if child_dir.resolve().is_relative_to(self._root):
                    safe_dirs.append(dname)
            dirnames[:] = safe_dirs

            for fname in sorted(filenames):
                if _TEMP_PART_FILE_RE.match(fname):
                    continue
                file_path = current_dir / fname
                if file_path.is_symlink():
                    continue
                resolved_file = file_path.resolve()
                if not resolved_file.is_relative_to(self._root):
                    continue
                try:
                    stat_res = resolved_file.stat()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    logger.warning(
                        "Local filesystem list stat failed: type=%s",
                        type(exc).__name__,
                    )
                    raise StorageUnavailableError(error_category="local_io_error") from exc

                rel_key = resolved_file.relative_to(self._root).as_posix()
                if clean_prefix is not None and not (
                    rel_key == clean_prefix or rel_key.startswith(f"{clean_prefix}/")
                ):
                    continue
                yield StoredObjectInfo(
                    storage_key=rel_key,
                    byte_size=stat_res.st_size,
                    last_modified=datetime.fromtimestamp(stat_res.st_mtime, tz=timezone.utc),
                )

    def check_ready(self) -> None:
        """Verify local storage root directory is accessible and writable without writing test objects."""
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            resolved_root = self._root.resolve()
            if not resolved_root.is_dir():
                raise StorageUnavailableError(error_category="local_not_directory")
            if not os.access(resolved_root, os.R_OK | os.W_OK | os.X_OK):
                raise StorageUnavailableError(error_category="local_permission_denied")
        except StorageUnavailableError:
            raise
        except OSError as exc:
            logger.warning(
                "Local filesystem readiness check failed: type=%s",
                type(exc).__name__,
            )
            raise StorageUnavailableError(error_category="local_io_error") from exc


class S3DocumentStorage:
    """Private S3 / MinIO DocumentStorage adapter with bounded streaming and zero public URLs."""

    def __init__(
        self,
        *,
        bucket: str,
        region: str = "ap-south-1",
        endpoint_url: str | None = None,
        key_prefix: str = "",
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        use_path_style: bool = False,
        server_side_encryption: Literal["AES256", "aws:kms", "none"] = "AES256",
        kms_key_id: str | None = None,
        connect_timeout_seconds: float = 5.0,
        read_timeout_seconds: float = 30.0,
        max_attempts: int = 3,
        client: Any | None = None,
    ) -> None:
        cleaned_bucket = bucket.strip()
        if (
            not cleaned_bucket
            or "\x00" in cleaned_bucket
            or "/" in cleaned_bucket
            or "\\" in cleaned_bucket
            or ".." in cleaned_bucket
        ):
            raise ValueError("S3 bucket name is invalid.")
        self._bucket = cleaned_bucket
        self._region = region.strip()
        if not self._region:
            raise ValueError("S3 region cannot be blank.")
        self._key_prefix = validate_storage_prefix(key_prefix.strip() or None) or ""
        self._server_side_encryption = server_side_encryption
        self._kms_key_id = kms_key_id.strip() if kms_key_id else None
        if self._server_side_encryption == "aws:kms" and not self._kms_key_id:
            raise ValueError("S3 KMS key ID is required when server_side_encryption is 'aws:kms'.")

        if client is not None:
            self._client = client
        else:
            import boto3
            from botocore.config import Config

            boto_config = Config(
                signature_version="s3v4",
                s3={"addressing_style": "path" if use_path_style else "auto"},
                connect_timeout=connect_timeout_seconds,
                read_timeout=read_timeout_seconds,
                retries={"max_attempts": max_attempts, "mode": "standard"},
            )
            client_kwargs: dict[str, Any] = {
                "service_name": "s3",
                "region_name": self._region,
                "config": boto_config,
            }
            if endpoint_url:
                client_kwargs["endpoint_url"] = endpoint_url
            if access_key_id and secret_access_key:
                client_kwargs["aws_access_key_id"] = access_key_id
                client_kwargs["aws_secret_access_key"] = secret_access_key
            self._client = boto3.client(**client_kwargs)

    @property
    def bucket(self) -> str:
        return self._bucket

    def _object_key(self, storage_key: str) -> str:
        validated = validate_storage_key(storage_key)
        if self._key_prefix:
            return f"{self._key_prefix}/{validated}"
        return validated

    def _object_prefix(self, prefix: str | None) -> str:
        clean_prefix = validate_storage_prefix(prefix)
        if self._key_prefix and clean_prefix:
            return f"{self._key_prefix}/{clean_prefix}/"
        if self._key_prefix:
            return f"{self._key_prefix}/"
        if clean_prefix:
            return f"{clean_prefix}/"
        return ""

    def _strip_prefix(self, object_key: str) -> str | None:
        if self._key_prefix:
            marker = f"{self._key_prefix}/"
            if not object_key.startswith(marker):
                return None
            return object_key[len(marker) :]
        return object_key

    def save_stream(
        self,
        *,
        storage_key: str,
        stream: BinaryIO,
        max_bytes: int = MAX_DOCUMENT_BYTES,
        chunk_size: int = STREAM_CHUNK_SIZE,
        header_validator: Callable[[bytes], None] | None = None,
    ) -> StoredDocumentObject:
        object_key = self._object_key(storage_key)
        initial_chunks, total_bytes = _read_stream_header_and_validate(
            stream=stream,
            max_bytes=max_bytes,
            chunk_size=chunk_size,
            header_validator=header_validator,
        )

        sha256 = hashlib.sha256()
        # Keep in-RAM footprint bounded to <= chunk_size (64 KB) while streaming hashes and uploads
        with tempfile.SpooledTemporaryFile(max_size=chunk_size, mode="w+b") as spool_fp:
            for initial_part in initial_chunks:
                sha256.update(initial_part)
                spool_fp.write(initial_part)
            initial_chunks.clear()

            while True:
                chunk = stream.read(chunk_size)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise AppError(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        code="FILE_TOO_LARGE",
                        message="Uploaded document exceeds the 15 MB maximum file size.",
                    )
                sha256.update(chunk)
                spool_fp.write(chunk)

            spool_fp.flush()
            spool_fp.seek(0)

            put_kwargs: dict[str, Any] = {
                "Bucket": self._bucket,
                "Key": object_key,
                "Body": spool_fp,
                "ContentLength": total_bytes,
                "ContentType": "application/octet-stream",
            }
            if self._server_side_encryption != "none":
                put_kwargs["ServerSideEncryption"] = self._server_side_encryption
                if self._server_side_encryption == "aws:kms" and self._kms_key_id:
                    put_kwargs["SSEKMSKeyId"] = self._kms_key_id

            try:
                self._client.put_object(**put_kwargs)
            except AppError:
                raise
            except Exception as exc:
                category = _classify_s3_error(exc)
                logger.warning(
                    "S3 object upload failed: category=%s type=%s",
                    category,
                    type(exc).__name__,
                )
                raise StorageUnavailableError(error_category=category) from exc

        return StoredDocumentObject(
            storage_key=storage_key,
            byte_size=total_bytes,
            sha256_checksum=sha256.hexdigest(),
        )

    def open_stream(
        self,
        storage_key: str,
        *,
        chunk_size: int = STREAM_CHUNK_SIZE,
    ) -> Iterator[bytes]:
        if chunk_size < 1 or chunk_size > STREAM_CHUNK_SIZE:
            raise ValueError(
                f"chunk_size must be between 1 and {STREAM_CHUNK_SIZE} bytes."
            )

        object_key = self._object_key(storage_key)
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=object_key)
        except AppError:
            raise
        except Exception as exc:
            if _is_s3_not_found(exc):
                raise AppError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="DOCUMENT_CONTENT_NOT_FOUND",
                    message="Document content is not available.",
                ) from exc
            category = _classify_s3_error(exc)
            logger.warning(
                "S3 object open failed: category=%s type=%s",
                category,
                type(exc).__name__,
            )
            raise StorageUnavailableError(error_category=category) from exc

        body = response["Body"]

        def _chunk_generator() -> Iterator[bytes]:
            try:
                iter_chunks = getattr(body, "iter_chunks", None)
                if callable(iter_chunks):
                    for chunk in iter_chunks(chunk_size=chunk_size):
                        if chunk:
                            yield chunk
                else:
                    while True:
                        chunk = body.read(chunk_size)
                        if not chunk:
                            break
                        yield chunk
            except AppError:
                raise
            except Exception as exc:
                category = _classify_s3_error(exc)
                logger.warning(
                    "S3 object stream read failed: category=%s type=%s",
                    category,
                    type(exc).__name__,
                )
                raise StorageUnavailableError(error_category=category) from exc
            finally:
                close_fn = getattr(body, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        pass

        return _chunk_generator()

    def delete(self, storage_key: str) -> bool:
        object_key = self._object_key(storage_key)
        try:
            self._client.delete_object(Bucket=self._bucket, Key=object_key)
            return True
        except AppError:
            raise
        except Exception as exc:
            if _is_s3_not_found(exc):
                return False
            category = _classify_s3_error(exc)
            logger.warning(
                "S3 object delete failed: category=%s type=%s",
                category,
                type(exc).__name__,
            )
            raise StorageUnavailableError(error_category=category) from exc

    def head_object(self, storage_key: str) -> StoredObjectInfo | None:
        object_key = self._object_key(storage_key)
        try:
            response = self._client.head_object(Bucket=self._bucket, Key=object_key)
        except AppError:
            raise
        except Exception as exc:
            if _is_s3_not_found(exc):
                return None
            category = _classify_s3_error(exc)
            logger.warning(
                "S3 head_object failed: category=%s type=%s",
                category,
                type(exc).__name__,
            )
            raise StorageUnavailableError(error_category=category) from exc

        raw_size = int(response.get("ContentLength", 0))
        raw_last_modified = response.get("LastModified")
        last_modified = (
            _to_utc_datetime(raw_last_modified)
            if isinstance(raw_last_modified, datetime)
            else datetime.now(timezone.utc)
        )
        return StoredObjectInfo(
            storage_key=storage_key,
            byte_size=raw_size,
            last_modified=last_modified,
        )

    def exists(self, storage_key: str) -> bool:
        return self.head_object(storage_key) is not None

    def list_objects(self, *, prefix: str | None = None) -> Iterator[StoredObjectInfo]:
        s3_prefix = self._object_prefix(prefix)
        continuation_token: str | None = None
        while True:
            list_kwargs: dict[str, Any] = {
                "Bucket": self._bucket,
                "MaxKeys": 1000,
            }
            if s3_prefix:
                list_kwargs["Prefix"] = s3_prefix
            if continuation_token is not None:
                list_kwargs["ContinuationToken"] = continuation_token

            try:
                response = self._client.list_objects_v2(**list_kwargs)
            except AppError:
                raise
            except Exception as exc:
                category = _classify_s3_error(exc)
                logger.warning(
                    "S3 list_objects_v2 failed: category=%s type=%s",
                    category,
                    type(exc).__name__,
                )
                raise StorageUnavailableError(error_category=category) from exc

            for entry in response.get("Contents", []) or []:
                raw_key = str(entry.get("Key", ""))
                if not raw_key or raw_key.endswith("/"):
                    continue
                logical_key = self._strip_prefix(raw_key)
                if not logical_key:
                    continue
                leaf = logical_key.rsplit("/", 1)[-1]
                if _TEMP_PART_FILE_RE.match(leaf):
                    continue
                raw_last_modified = entry.get("LastModified")
                last_modified = (
                    _to_utc_datetime(raw_last_modified)
                    if isinstance(raw_last_modified, datetime)
                    else datetime.now(timezone.utc)
                )
                yield StoredObjectInfo(
                    storage_key=logical_key,
                    byte_size=int(entry.get("Size", 0)),
                    last_modified=last_modified,
                )

            if not response.get("IsTruncated"):
                break
            continuation_token = response.get("NextContinuationToken")
            if not continuation_token:
                break

    def check_ready(self) -> None:
        """Verify S3/MinIO bucket reachability via HeadBucket without writing any test objects."""
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except AppError:
            raise
        except Exception as exc:
            category = _classify_s3_error(exc)
            logger.warning(
                "S3 readiness check failed: category=%s type=%s",
                category,
                type(exc).__name__,
            )
            raise StorageUnavailableError(error_category=category) from exc


def build_document_storage(settings: Settings) -> DocumentStorage:
    """Build the configured DocumentStorage adapter from application settings."""
    if settings.document_storage_backend == "local":
        return LocalFilesystemStorage(settings.document_storage_root)

    if settings.document_storage_backend == "s3":
        if not settings.s3_bucket:
            raise ValueError("S3_BUCKET is required when DOCUMENT_STORAGE_BACKEND is 's3'.")
        access_key = (
            settings.s3_access_key_id.get_secret_value().strip()
            if settings.s3_access_key_id is not None
            else None
        )
        secret_key = (
            settings.s3_secret_access_key.get_secret_value().strip()
            if settings.s3_secret_access_key is not None
            else None
        )
        return S3DocumentStorage(
            bucket=settings.s3_bucket,
            region=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url,
            key_prefix=settings.s3_key_prefix,
            access_key_id=access_key,
            secret_access_key=secret_key,
            use_path_style=settings.s3_use_path_style,
            server_side_encryption=settings.s3_server_side_encryption,
            kms_key_id=settings.s3_kms_key_id,
            connect_timeout_seconds=settings.s3_connect_timeout_seconds,
            read_timeout_seconds=settings.s3_read_timeout_seconds,
            max_attempts=settings.s3_max_attempts,
        )

    raise ValueError(
        f"Unsupported DOCUMENT_STORAGE_BACKEND: {settings.document_storage_backend!r}"
    )

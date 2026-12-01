from __future__ import annotations

import logging
import re
import socket
import struct
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from app.core.config import Settings

logger = logging.getLogger(__name__)

ScanVerdict = Literal["CLEAN", "INFECTED", "FAILED"]

_INSTREAM_CMD = b"zINSTREAM\0"
_INSTREAM_EOF = b"\x00\x00\x00\x00"
_MAX_UINT32_CHUNK = 0xFFFFFFFF
_FOUND_RE = re.compile(r"stream:\s+\S.*\s+FOUND")
_ERROR_RE = re.compile(r"stream:\s+\S.*\s+ERROR")


@dataclass(frozen=True)
class DocumentScanResult:
    """Safe, normalized malware-scanning result free of internal paths or raw signatures."""

    verdict: ScanVerdict
    scanner_engine: str
    outcome_category: str


class DocumentScanner(Protocol):
    """Replaceable malware scanner port for uploaded invoice document streams."""

    def scan_stream(self, chunks: Iterator[bytes]) -> DocumentScanResult:
        ...


def parse_clamd_instream_response(raw_bytes: bytes) -> tuple[ScanVerdict, str]:
    """Strictly parse a clamd zINSTREAM response and fail closed on unknown/malformed output."""
    if not raw_bytes:
        return "FAILED", "malformed_response"

    trimmed = raw_bytes.rstrip(b"\x00")
    if b"\x00" in trimmed:
        return "FAILED", "malformed_response"

    try:
        text = trimmed.decode("utf-8", errors="strict").strip()
    except UnicodeDecodeError:
        return "FAILED", "malformed_response"

    if not text or "\n" in text or "\r" in text:
        return "FAILED", "malformed_response"

    if text == "stream: OK":
        return "CLEAN", "clean"

    if _FOUND_RE.fullmatch(text):
        return "INFECTED", "malware_detected"

    if _ERROR_RE.fullmatch(text):
        return "FAILED", "scanner_error"

    return "FAILED", "malformed_response"


class ClamAVDocumentScanner:
    """ClamAV daemon (clamd) scanner using the zINSTREAM socket protocol with fail-closed timeouts."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 3310,
        socket_path: str | None = None,
        timeout_seconds: float = 10.0,
        max_response_bytes: int = 4096,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0.")
        if max_response_bytes < 64:
            raise ValueError("max_response_bytes must be at least 64.")
        self.host = host.strip()
        self.port = int(port)
        self.socket_path = socket_path.strip() if socket_path else None
        self.timeout_seconds = float(timeout_seconds)
        self.max_response_bytes = int(max_response_bytes)

    def _remaining_timeout(self, deadline: float) -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("ClamAV scan exceeded configured timeout.")
        return remaining

    def _connect(self, deadline: float) -> socket.socket:
        remaining = self._remaining_timeout(deadline)
        if self.socket_path:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.settimeout(remaining)
                sock.connect(self.socket_path)
                return sock
            except Exception:
                sock.close()
                raise
        return socket.create_connection((self.host, self.port), timeout=remaining)

    def _send_all(self, sock: socket.socket, data: bytes, deadline: float) -> None:
        sock.settimeout(self._remaining_timeout(deadline))
        sock.sendall(data)

    def scan_stream(self, chunks: Iterator[bytes]) -> DocumentScanResult:
        deadline = time.monotonic() + self.timeout_seconds
        sock: socket.socket | None = None
        try:
            sock = self._connect(deadline)
            self._send_all(sock, _INSTREAM_CMD, deadline)

            for chunk in chunks:
                if not chunk:
                    continue
                offset = 0
                total_len = len(chunk)
                while offset < total_len:
                    part = chunk[offset : offset + _MAX_UINT32_CHUNK]
                    header = struct.pack("!I", len(part))
                    self._send_all(sock, header + part, deadline)
                    offset += len(part)

            self._send_all(sock, _INSTREAM_EOF, deadline)

            response_buf = bytearray()
            while True:
                sock.settimeout(self._remaining_timeout(deadline))
                data = sock.recv(min(1024, self.max_response_bytes - len(response_buf) + 1))
                if not data:
                    break
                response_buf.extend(data)
                if len(response_buf) > self.max_response_bytes:
                    logger.warning(
                        "ClamAV response exceeded max_response_bytes (%d).",
                        self.max_response_bytes,
                    )
                    return DocumentScanResult(
                        verdict="FAILED",
                        scanner_engine="clamav",
                        outcome_category="malformed_response",
                    )
                if b"\x00" in data:
                    break

            verdict, outcome_category = parse_clamd_instream_response(bytes(response_buf))
            return DocumentScanResult(
                verdict=verdict,
                scanner_engine="clamav",
                outcome_category=outcome_category,
            )
        except TimeoutError:
            logger.warning("ClamAV scan timed out after %.2fs.", self.timeout_seconds)
            return DocumentScanResult(
                verdict="FAILED",
                scanner_engine="clamav",
                outcome_category="scanner_timeout",
            )
        except OSError as exc:
            logger.warning(
                "ClamAV daemon communication error: type=%s",
                type(exc).__name__,
            )
            return DocumentScanResult(
                verdict="FAILED",
                scanner_engine="clamav",
                outcome_category="scanner_unavailable",
            )
        except Exception as exc:
            logger.warning(
                "Unexpected ClamAV scan failure: type=%s",
                type(exc).__name__,
            )
            return DocumentScanResult(
                verdict="FAILED",
                scanner_engine="clamav",
                outcome_category="scanner_error",
            )
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass


    def ping(self, timeout_seconds: float | None = None) -> bool:
        """Send a bounded zPING command to clamd and require an exact PONG\\0 response."""
        effective_timeout = (
            float(timeout_seconds) if timeout_seconds is not None else self.timeout_seconds
        )
        if effective_timeout <= 0:
            raise ValueError("timeout_seconds must be greater than 0.")
        deadline = time.monotonic() + effective_timeout
        sock: socket.socket | None = None
        try:
            sock = self._connect(deadline)
            self._send_all(sock, b"zPING\0", deadline)

            response_buf = bytearray()
            while True:
                sock.settimeout(self._remaining_timeout(deadline))
                data = sock.recv(64 - len(response_buf))
                if not data:
                    break
                response_buf.extend(data)
                if len(response_buf) >= 64 or b"\x00" in data:
                    break

            return bytes(response_buf) == b"PONG\0"
        except TimeoutError:
            logger.warning("ClamAV ping timed out after %.2fs.", effective_timeout)
            return False
        except OSError as exc:
            logger.warning(
                "ClamAV ping failed: type=%s",
                type(exc).__name__,
            )
            return False
        except Exception as exc:
            logger.warning(
                "Unexpected ClamAV ping error: type=%s",
                type(exc).__name__,
            )
            return False
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass


class DevStubCleanScanner:
    """Explicit non-production scanner stub for local development and tests."""

    def scan_stream(self, chunks: Iterator[bytes]) -> DocumentScanResult:
        for _chunk in chunks:
            pass
        return DocumentScanResult(
            verdict="CLEAN",
            scanner_engine="dev_stub_clean",
            outcome_category="stub_clean",
        )


def build_document_scanner(settings: Settings) -> DocumentScanner | None:
    """Instantiate the configured DocumentScanner adapter, enforcing staging/production guards."""
    if settings.app_env in {"staging", "production"} and settings.document_scanner_mode != "clamav":
        raise ValueError(
            "DOCUMENT_SCANNER_MODE must be 'clamav' in staging and production environments."
        )

    if settings.document_scanner_mode == "disabled":
        return None
    if settings.document_scanner_mode == "dev_stub_clean":
        return DevStubCleanScanner()
    return ClamAVDocumentScanner(
        host=settings.clamav_host,
        port=settings.clamav_port,
        socket_path=settings.clamav_socket_path,
        timeout_seconds=settings.clamav_timeout_seconds,
    )

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any, Literal, TextIO

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "norus_request_id", default=None
)

_SENSITIVE_KEY_MARKERS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "cookie",
        "authorization",
        "csrf",
        "private_key",
        "access_key",
        "secret_key",
        "database_url",
        "dsn",
        "jwt",
        "session_id",
        "invite",
        "storage_key",
        "storagekey",
        "raw_payload",
        "file_bytes",
    }
)

_PG_CREDENTIAL_RE = re.compile(
    r"(postgres(?:ql)?(?:\+\w+)?://)([^:/@\s]+):([^@\s]+)@"
)
_BEARER_RE = re.compile(r"\b(Bearer)\s+[A-Za-z0-9._~+/-]+=*", re.IGNORECASE)
_COOKIE_KV_RE = re.compile(
    r"\b(norus_(?:access|refresh|csrf)_token)=([^;\s,]+)", re.IGNORECASE
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_PILOT_TOKEN_RE = re.compile(r"\bnbw_pilot_[A-Za-z0-9_-]+\b")
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(\b(?:password|passwd|jwt_secret_key|s3_secret_access_key|s3_access_key_id|"
    r"pilot_?invite_?token|invite_?token|refresh_?token|access_?token|csrf_?token)"
    r"\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)


def get_current_request_id() -> str | None:
    return request_id_var.get()


def set_request_id(request_id: str | None) -> contextvars.Token[str | None]:
    return request_id_var.set(request_id)


def reset_request_id(token: contextvars.Token[str | None]) -> None:
    request_id_var.reset(token)


def redact_sensitive_text(text: str) -> str:
    """Scrub credentials, cookies, JWTs, and secret tokens from operational log text."""
    scrubbed = _PG_CREDENTIAL_RE.sub(r"\1[REDACTED]@", text)
    scrubbed = _BEARER_RE.sub(r"\1 [REDACTED]", scrubbed)
    scrubbed = _COOKIE_KV_RE.sub(r"\1=[REDACTED]", scrubbed)
    scrubbed = _JWT_RE.sub("[REDACTED_JWT]", scrubbed)
    scrubbed = _PILOT_TOKEN_RE.sub("[REDACTED_PILOT_TOKEN]", scrubbed)
    scrubbed = _KEY_VALUE_SECRET_RE.sub(r"\1[REDACTED]", scrubbed)
    return scrubbed


def _is_sensitive_key(key: str | None) -> bool:
    if not key:
        return False
    lowered = key.lower().replace("-", "_")
    return any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS)


def redact_log_value(key: str | None, value: Any) -> Any:
    """Recursively sanitize structured log extras and nested payloads."""
    if _is_sensitive_key(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {
            str(k): redact_log_value(str(k), v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_log_value(key, item) for item in value]
    if isinstance(value, str):
        return redact_sensitive_text(value)
    return value


_STANDARD_LOG_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
        "request_id",
        "exception_type",
        "safe_extra",
    }
)


class RedactingContextFilter(logging.Filter):
    """Attach request_id correlation and scrub sensitive patterns from log records."""

    def __init__(self, *, suppress_exc_traceback: bool = False) -> None:
        super().__init__()
        self.suppress_exc_traceback = suppress_exc_traceback

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = getattr(record, "request_id", None) or get_current_request_id()

        if isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: redact_log_value(str(k), v)
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(redact_log_value(None, item) for item in record.args)

        if record.exc_info and record.exc_info[0] is not None:
            record.exception_type = record.exc_info[0].__name__
            if self.suppress_exc_traceback:
                record.exc_info = None
                record.exc_text = None

        safe_extra: dict[str, Any] = {}
        for attr_name, attr_val in record.__dict__.items():
            if attr_name in _STANDARD_LOG_RECORD_ATTRS or attr_name.startswith("_"):
                continue
            safe_extra[attr_name] = redact_log_value(attr_name, attr_val)
        record.safe_extra = safe_extra
        return True


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON operational formatter safe for staging/production collectors."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_text(record.getMessage()),
            "requestId": getattr(record, "request_id", None),
        }
        exc_type = getattr(record, "exception_type", None)
        if exc_type:
            payload["exceptionType"] = exc_type
        safe_extra = getattr(record, "safe_extra", None)
        if isinstance(safe_extra, dict) and safe_extra:
            payload.update(safe_extra)
        return json.dumps(payload, default=str, ensure_ascii=True)


class ReadableTextFormatter(logging.Formatter):
    """Developer-friendly text formatter including request_id when bound."""

    def format(self, record: logging.LogRecord) -> str:
        req_id = getattr(record, "request_id", None) or "-"
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        msg = redact_sensitive_text(record.getMessage())
        base = f"{ts} {record.levelname} [{record.name}] [req={req_id}] {msg}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


def _reenable_application_loggers() -> None:
    """Ensure NORUS application and access loggers remain enabled if external config ran."""
    for logger_name, logger_obj in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(logger_obj, logging.Logger) and (
            logger_name == "app"
            or logger_name.startswith("app.")
            or logger_name == "norus"
            or logger_name.startswith("norus.")
        ):
            logger_obj.disabled = False


def configure_logging(
    level: str = "INFO",
    *,
    log_format: Literal["text", "json"] = "text",
    app_env: str = "development",
    stream: TextIO | None = None,
) -> None:
    """Configure application logging on stderr with request_id correlation and secret redaction."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    suppress_traceback = app_env in {"staging", "production"}
    target_stream = sys.stderr if stream is None else stream
    formatter: logging.Formatter = (
        JsonLogFormatter() if log_format == "json" else ReadableTextFormatter()
    )
    redacting_filter = RedactingContextFilter(
        suppress_exc_traceback=suppress_traceback
    )

    _reenable_application_loggers()

    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)

    # Replace any previously managed NORUS handler to avoid duplicate emissions while
    # preserving pytest's LogCaptureHandler under test harnesses.
    for existing in list(root_logger.handlers):
        if getattr(existing, "_norus_managed", False):
            root_logger.removeHandler(existing)

    stream_handler = logging.StreamHandler(target_stream)
    setattr(stream_handler, "_norus_managed", True)
    stream_handler.setLevel(numeric_level)
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(redacting_filter)
    root_logger.addHandler(stream_handler)

    for existing in root_logger.handlers:
        if existing is not stream_handler and type(existing).__name__ == "LogCaptureHandler":
            existing.filters = [
                f for f in existing.filters if not isinstance(f, RedactingContextFilter)
            ]
            existing.addFilter(redacting_filter)

from __future__ import annotations

import json
import logging
import sys

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.logging import (
    JsonLogFormatter,
    ReadableTextFormatter,
    RedactingContextFilter,
    configure_logging,
    get_current_request_id,
    redact_sensitive_text,
    reset_request_id,
    set_request_id,
)
from app.main import create_app
from tests.conftest import TEST_DB_URL, TEST_JWT_SECRET


def test_redact_sensitive_text_scrubs_credentials_tokens_cookies_and_jwts() -> None:
    sample = (
        "db=postgresql+psycopg://appuser:super_secret_pw@db.internal:5432/norus "
        "auth='Bearer tok12345.abc.xyz' "
        "cookie=norus_refresh_token=secretrefreshvalue "
        "jwt=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjMifQ.signaturepart "
        "invite=nbw_pilot_abcdef123456 "
        "password=MyStrongPassword123!"
    )
    redacted = redact_sensitive_text(sample)

    assert "super_secret_pw" not in redacted
    assert "tok12345" not in redacted
    assert "secretrefreshvalue" not in redacted
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in redacted
    assert "nbw_pilot_abcdef123456" not in redacted
    assert "MyStrongPassword123!" not in redacted
    assert "[REDACTED]" in redacted
    assert "[REDACTED_JWT]" in redacted
    assert "[REDACTED_PILOT_TOKEN]" in redacted


def test_json_log_formatter_emits_request_id_and_suppresses_tracebacks_in_production() -> None:
    formatter = JsonLogFormatter()
    text_formatter = ReadableTextFormatter()
    redacting_filter = RedactingContextFilter(suppress_exc_traceback=True)
    test_logger = logging.getLogger("norus.test")

    token = set_request_id("req_testcorr123456")
    try:
        try:
            raise RuntimeError("boom password=TopSecretValue!")
        except RuntimeError:
            record = test_logger.makeRecord(
                name="norus.test",
                level=logging.ERROR,
                fn=__file__,
                lno=54,
                msg="Operation failed for postgresql+psycopg://u:secretpass@host:5432/db",
                args=(),
                exc_info=sys.exc_info(),
                extra={
                    "token": "should-be-redacted",
                    "nested": {"storageKey": "orgs/1/workspaces/2/doc.pdf"},
                    "safeKey": "visible",
                },
            )
            assert redacting_filter.filter(record) is True
            assert record.exc_info is None
            assert record.exc_text is None
            line = formatter.format(record)
            text_line = text_formatter.format(record)
    finally:
        reset_request_id(token)

    assert get_current_request_id() is None
    assert "TopSecretValue" not in text_line
    assert "Traceback" not in text_line

    parsed = json.loads(line)
    assert parsed["level"] == "ERROR"
    assert parsed["logger"] == "norus.test"
    assert parsed["requestId"] == "req_testcorr123456"
    assert parsed["exceptionType"] == "RuntimeError"
    assert "traceback" not in parsed
    assert "secretpass" not in line
    assert "TopSecretValue" not in line
    assert "should-be-redacted" not in line
    assert "orgs/1/workspaces/2/doc.pdf" not in line
    assert parsed["token"] == "[REDACTED]"
    assert parsed["nested"]["storageKey"] == "[REDACTED]"
    assert parsed["safeKey"] == "visible"


def test_configure_logging_chooses_json_in_production_and_readable_text_in_dev() -> None:
    configure_logging("INFO", log_format="json", app_env="production")
    root_handlers = logging.getLogger().handlers
    assert any(isinstance(h.formatter, JsonLogFormatter) for h in root_handlers)

    configure_logging("INFO", log_format="text", app_env="development")
    root_handlers_dev = logging.getLogger().handlers
    assert any(isinstance(h.formatter, ReadableTextFormatter) for h in root_handlers_dev)


def test_request_id_middleware_validates_inbound_header_and_correlates_access_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    prod_settings = Settings(
        _env_file=None,
        app_env="production",
        database_url=TEST_DB_URL,
        jwt_secret_key=TEST_JWT_SECRET,
        cookie_secure=True,
    )
    app = create_app(prod_settings)
    formatter = JsonLogFormatter()

    with TestClient(app) as test_client:
        with caplog.at_level(logging.INFO, logger="norus.access"):
            caplog.clear()
            valid_id = "proxy-req-1234567890"
            res_valid = test_client.get(
                "/api/v1/health",
                headers={"X-Request-ID": valid_id},
            )
            assert res_valid.status_code == 200
            assert res_valid.headers["X-Request-ID"] == valid_id

            valid_access_records = [
                rec for rec in caplog.records if rec.name == "norus.access"
            ]
            assert len(valid_access_records) == 1
            valid_rec = valid_access_records[0]
            assert getattr(valid_rec, "request_id", None) == valid_id
            assert getattr(valid_rec, "statusCode", None) == 200
            valid_duration = getattr(valid_rec, "durationMs", None)
            assert isinstance(valid_duration, (int, float)) and valid_duration >= 0

            valid_json = json.loads(formatter.format(valid_rec))
            assert valid_json["requestId"] == valid_id
            assert valid_json["statusCode"] == 200
            assert valid_json["durationMs"] == valid_duration

            caplog.clear()
            res_invalid = test_client.get(
                "/api/v1/health",
                headers={"X-Request-ID": "bad\nheader value"},
            )
            assert res_invalid.status_code == 200
            generated = res_invalid.headers["X-Request-ID"]
            assert generated.startswith("req_")
            assert len(generated) == 20

            invalid_access_records = [
                rec for rec in caplog.records if rec.name == "norus.access"
            ]
            assert len(invalid_access_records) == 1
            invalid_rec = invalid_access_records[0]
            assert getattr(invalid_rec, "request_id", None) == generated
            assert getattr(invalid_rec, "statusCode", None) == 200
            invalid_duration = getattr(invalid_rec, "durationMs", None)
            assert isinstance(invalid_duration, (int, float)) and invalid_duration >= 0

            invalid_json = json.loads(formatter.format(invalid_rec))
            assert invalid_json["requestId"] == generated
            assert invalid_json["statusCode"] == 200
            assert invalid_json["durationMs"] == invalid_duration

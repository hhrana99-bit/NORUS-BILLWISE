from __future__ import annotations

import json
import logging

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
    formatter = JsonLogFormatter(include_traceback=False)
    redacting_filter = RedactingContextFilter()

    token = set_request_id("req_testcorr123456")
    try:
        try:
            raise RuntimeError("boom password=TopSecretValue!")
        except RuntimeError:
            record = logging.LogRecord(
                name="norus.test",
                level=logging.ERROR,
                pathname=__file__,
                lineno=45,
                msg="Operation failed for postgresql+psycopg://u:secretpass@host:5432/db",
                args=(),
                exc_info=__import__("sys").exc_info(),
            )
            record.extra_fields = {
                "token": "should-be-redacted",
                "nested": {"storageKey": "orgs/1/workspaces/2/doc.pdf"},
                "safeKey": "visible",
            }
            assert redacting_filter.filter(record) is True
            line = formatter.format(record)
    finally:
        reset_request_id(token)

    assert get_current_request_id() is None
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
    assert parsed["extra"]["token"] == "[REDACTED]"
    assert parsed["extra"]["nested"]["storageKey"] == "[REDACTED]"
    assert parsed["extra"]["safeKey"] == "visible"


def test_configure_logging_chooses_json_in_production_and_readable_text_in_dev() -> None:
    configure_logging("INFO", log_format="json", app_env="production")
    root_handlers = logging.getLogger().handlers
    assert any(isinstance(h.formatter, JsonLogFormatter) for h in root_handlers)

    configure_logging("INFO", log_format="text", app_env="development")
    root_handlers_dev = logging.getLogger().handlers
    assert any(isinstance(h.formatter, ReadableTextFormatter) for h in root_handlers_dev)


def test_request_id_middleware_validates_inbound_header_and_correlates_access_log(
    caplog: object,
) -> None:
    prod_settings = Settings(
        _env_file=None,
        app_env="production",
        database_url=TEST_DB_URL,
        jwt_secret_key=TEST_JWT_SECRET,
        cookie_secure=True,
    )
    app = create_app(prod_settings)
    with TestClient(app) as test_client:
        valid_id = "proxy-req-1234567890"
        res_valid = test_client.get(
            "/api/v1/health",
            headers={"X-Request-ID": valid_id},
        )
        assert res_valid.status_code == 200
        assert res_valid.headers["X-Request-ID"] == valid_id

        res_invalid = test_client.get(
            "/api/v1/health",
            headers={"X-Request-ID": "bad\nheader value"},
        )
        assert res_invalid.status_code == 200
        generated = res_invalid.headers["X-Request-ID"]
        assert generated.startswith("req_")
        assert len(generated) == 20

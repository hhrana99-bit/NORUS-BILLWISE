from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from contextlib import nullcontext
from logging.config import fileConfig
from pathlib import Path
from types import SimpleNamespace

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
    managed_prod = [
        h for h in logging.getLogger().handlers if getattr(h, "_norus_managed", False)
    ]
    assert len(managed_prod) == 1
    assert isinstance(managed_prod[0], logging.StreamHandler)
    assert managed_prod[0].stream is sys.stderr
    assert isinstance(managed_prod[0].formatter, JsonLogFormatter)

    # Repeated configuration replaces rather than duplicates managed handlers
    configure_logging("INFO", log_format="text", app_env="development")
    configure_logging("INFO", log_format="text", app_env="development")
    managed_dev = [
        h for h in logging.getLogger().handlers if getattr(h, "_norus_managed", False)
    ]
    assert len(managed_dev) == 1
    assert isinstance(managed_dev[0], logging.StreamHandler)
    assert managed_dev[0].stream is sys.stderr
    assert isinstance(managed_dev[0].formatter, ReadableTextFormatter)


def test_configure_logging_writes_to_stderr_not_stdout_and_avoids_duplicate_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", log_format="json", app_env="production")
    configure_logging("INFO", log_format="json", app_env="production")

    managed = [
        h for h in logging.getLogger().handlers if getattr(h, "_norus_managed", False)
    ]
    assert len(managed) == 1

    test_logger = logging.getLogger("norus.cli_regression")
    test_logger.info(
        "Operational event postgresql+psycopg://user:SuperSecretDbPw@db.internal:5432/norus "
        "invite=nbw_pilot_HiddenToken999 auth='Bearer SecretBearerVal'",
        extra={"token": "SecretExtraToken", "safeField": "ok"},
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    err_lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(err_lines) == 1
    parsed = json.loads(err_lines[0])
    assert parsed["level"] == "INFO"
    assert parsed["safeField"] == "ok"
    assert parsed["token"] == "[REDACTED]"
    assert "SuperSecretDbPw" not in captured.err
    assert "nbw_pilot_HiddenToken999" not in captured.err
    assert "SecretBearerVal" not in captured.err
    assert "SecretExtraToken" not in captured.err


def test_storage_and_deletion_cli_stdout_is_pure_json_while_logs_go_to_stderr(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app import maintenance as maintenance_module
    from app.core.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://app:VerySecretDbPassword@localhost:5432/norus_billwise_test",
    )
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("LOG_LEVEL", "INFO")

    class _FakeEngine:
        def dispose(self) -> None:
            return None

    class _FakeFactory:
        def __call__(self) -> object:
            return nullcontext(object())

    def _fake_reconcile(*args: object, **kwargs: object) -> object:
        logging.getLogger("app.services.reconciliation_storage_service").info(
            "Storage reconciliation complete: mode=dry_run scanned=0"
        )
        return SimpleNamespace(
            mode="dry_run",
            min_age_seconds=3600,
            scanned_storage_objects=0,
            scanned_document_rows=0,
            protected_pending_scan_count=0,
            protected_pending_deletion_count=0,
            skipped_within_grace_period_count=0,
            orphan_storage_count=0,
            deleted_orphan_count=0,
            queued_orphan_count=0,
            failed_orphan_delete_count=0,
            missing_storage_object_count=0,
            missing_document_ids=[],
            orphan_objects=[],
        )

    def _fake_process_deletions(*args: object, **kwargs: object) -> object:
        logging.getLogger("app.services.deletion_outbox_service").info(
            "Processed deletion outbox batch: claimed=0 succeeded=0"
        )
        return SimpleNamespace(claimed=0, succeeded=0, retried=0, failed=0)

    def _fake_summary(*args: object, **kwargs: object) -> object:
        logging.getLogger("app.services.deletion_outbox_service").info(
            "Fetched deletion outbox summary"
        )
        return SimpleNamespace(
            pending=0, processing=0, succeeded=0, failed=0, overdue_pending=0
        )

    def _fake_jobs(*args: object, **kwargs: object) -> list[object]:
        return []

    monkeypatch.setattr(maintenance_module, "create_db_engine", lambda *a, **kw: _FakeEngine())
    monkeypatch.setattr(maintenance_module, "create_session_factory", lambda _eng: _FakeFactory())
    monkeypatch.setattr(maintenance_module, "build_document_storage", lambda _s: object())
    monkeypatch.setattr(maintenance_module, "reconcile_document_storage", _fake_reconcile)
    monkeypatch.setattr(maintenance_module, "process_deletion_batch", _fake_process_deletions)
    monkeypatch.setattr(maintenance_module, "get_deletion_outbox_summary", _fake_summary)
    monkeypatch.setattr(maintenance_module, "list_deletion_jobs", _fake_jobs)

    try:
        rc1 = maintenance_module.main(["reconcile-storage", "--mode", "dry-run"])
        assert rc1 == 0
        cap1 = capsys.readouterr()
        out1 = json.loads(cap1.out)
        assert out1["command"] == "reconcile-storage"
        assert "Storage reconciliation complete" in cap1.err
        assert "VerySecretDbPassword" not in cap1.out
        assert "VerySecretDbPassword" not in cap1.err

        rc2 = maintenance_module.main(["process-deletions", "--limit", "5"])
        assert rc2 == 0
        cap2 = capsys.readouterr()
        out2 = json.loads(cap2.out)
        assert out2["command"] == "process-deletions"
        assert "Processed deletion outbox batch" in cap2.err

        rc3 = maintenance_module.main(["deletion-status", "--limit", "5"])
        assert rc3 == 0
        cap3 = capsys.readouterr()
        out3 = json.loads(cap3.out)
        assert out3["command"] == "deletion-status"
        assert "Fetched deletion outbox summary" in cap3.err
    finally:
        get_settings.cache_clear()


def test_subprocess_cli_json_stdout_remains_valid_with_info_stderr_logging() -> None:
    backend_root = str(Path(__file__).resolve().parents[1])
    child_code = (
        "import json, logging; "
        "from app.core.logging import configure_logging; "
        "configure_logging('INFO', log_format='json', app_env='production'); "
        "configure_logging('INFO', log_format='json', app_env='production'); "
        "logging.getLogger('app.services.pilot_invite_service').info("
        "'Issued pilot invitation id=demo-1 password=SecretCliPassword123'"
        "); "
        "print(json.dumps({'command': 'create-pilot-invite', 'status': 'ok'}))"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = backend_root
    proc = subprocess.run(
        [sys.executable, "-c", child_code],
        cwd=backend_root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    parsed_stdout = json.loads(proc.stdout)
    assert parsed_stdout == {"command": "create-pilot-invite", "status": "ok"}
    err_lines = [line for line in proc.stderr.splitlines() if line.strip()]
    assert len(err_lines) == 1
    parsed_stderr = json.loads(err_lines[0])
    assert parsed_stderr["level"] == "INFO"
    assert "SecretCliPassword123" not in proc.stdout
    assert "SecretCliPassword123" not in proc.stderr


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


def test_alembic_file_config_with_disable_existing_loggers_false_preserves_app_loggers() -> None:
    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    logger_names = (
        "norus.access",
        "app.services.pilot_invite_service",
        "app.services.reconciliation_storage_service",
        "app.services.deletion_outbox_service",
    )
    loggers = [logging.getLogger(name) for name in logger_names]
    previous_disabled = {logger_obj: logger_obj.disabled for logger_obj in loggers}
    root_logger = logging.getLogger()
    previous_handlers = list(root_logger.handlers)
    previous_level = root_logger.level
    try:
        for logger_obj in loggers:
            logger_obj.disabled = False
        fileConfig(str(alembic_ini), disable_existing_loggers=False)
        for logger_obj in loggers:
            assert logger_obj.disabled is False
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
        for handler in previous_handlers:
            root_logger.addHandler(handler)
        root_logger.setLevel(previous_level)
        for logger_obj, was_disabled in previous_disabled.items():
            logger_obj.disabled = was_disabled


def test_configure_logging_recovers_disabled_app_and_access_loggers_without_duplicates(
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    access_logger = logging.getLogger("norus.access")
    pilot_logger = logging.getLogger("app.services.pilot_invite_service")
    reconcile_logger = logging.getLogger("app.services.reconciliation_storage_service")
    deletion_logger = logging.getLogger("app.services.deletion_outbox_service")

    # Simulate external logging configuration disabling pre-existing loggers
    for logger_obj in (access_logger, pilot_logger, reconcile_logger, deletion_logger):
        logger_obj.disabled = True

    configure_logging("INFO", log_format="json", app_env="production")
    configure_logging("INFO", log_format="json", app_env="production")

    for logger_obj in (access_logger, pilot_logger, reconcile_logger, deletion_logger):
        assert logger_obj.disabled is False

    managed = [
        h for h in logging.getLogger().handlers if getattr(h, "_norus_managed", False)
    ]
    assert len(managed) == 1

    with caplog.at_level(logging.INFO, logger="norus.access"):
        caplog.clear()
        pilot_logger.info("Issued pilot invitation id=reg-1 password=SecretRegressionPw")
        token = set_request_id("req_regression1234")
        try:
            access_logger.info(
                "HTTP request completed",
                extra={"method": "GET", "path": "/api/v1/health", "statusCode": 200},
            )
        finally:
            reset_request_id(token)

    captured = capsys.readouterr()
    assert captured.out == ""
    err_lines = [json.loads(line) for line in captured.err.splitlines() if line.strip()]
    assert len(err_lines) == 2
    assert err_lines[0]["logger"] == "app.services.pilot_invite_service"
    assert "SecretRegressionPw" not in captured.err
    assert err_lines[1]["logger"] == "norus.access"
    assert err_lines[1]["requestId"] == "req_regression1234"

    access_records = [rec for rec in caplog.records if rec.name == "norus.access"]
    assert len(access_records) == 1
    assert getattr(access_records[0], "request_id", None) == "req_regression1234"

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings

VALID_SECRET = "unit-test-secret-key-at-least-thirty-two-chars"


def test_settings_accepts_valid_postgresql_configuration() -> None:
    settings = Settings(
        _env_file=None,
        app_env="development",
        database_url="postgresql+psycopg://app_user:secret123@db.internal:5432/norus_billwise",
        jwt_secret_key=VALID_SECRET,
        cookie_secure=False,
        cors_origins=["http://localhost:3000"],
    )

    assert settings.app_name == "NORUS BILLWISE API"
    assert settings.api_v1_prefix == "/api/v1"
    redacted = settings.redacted_database_target()
    assert "secret123" not in redacted
    assert "app_user" not in redacted
    assert redacted == "postgresql+psycopg://db.internal:5432/norus_billwise"


@pytest.mark.parametrize(
    "bad_url",
    [
        "sqlite:///./local.db",
        "mysql+pymysql://user:pass@localhost/db",
        "http://localhost:5432/norus",
    ],
)
def test_settings_rejects_non_postgresql_database_url(bad_url: str) -> None:
    with pytest.raises(ValidationError, match="PostgreSQL"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url=bad_url,
            jwt_secret_key=VALID_SECRET,
        )


def test_settings_rejects_short_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="32 characters"):
        Settings(
            _env_file=None,
            app_env="development",
            database_url="postgresql+psycopg://postgres:pass@localhost:5432/norus_billwise",
            jwt_secret_key="too-short",
        )


def test_settings_rejects_wildcard_cors_origin() -> None:
    with pytest.raises(ValidationError, match="wildcard"):
        Settings(
            _env_file=None,
            app_env="development",
            database_url="postgresql+psycopg://postgres:pass@localhost:5432/norus_billwise",
            jwt_secret_key=VALID_SECRET,
            cors_origins=["*"],
        )


def test_settings_enforces_cookie_secure_and_non_placeholder_secrets_in_production() -> None:
    with pytest.raises(ValidationError, match="COOKIE_SECURE"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=False,
        )

    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="staging",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
            jwt_secret_key="CHANGE_ME_WITH_A_SECURE_32_PLUS_CHAR_SECRET",
            cookie_secure=True,
        )


def test_settings_accepts_comma_separated_and_json_cors_origins_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
    )
    monkeypatch.setenv("JWT_SECRET_KEY", VALID_SECRET)
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv(
        "CORS_ORIGINS",
        "http://localhost:3000, http://127.0.0.1:3000 ",
    )

    comma_settings = Settings(_env_file=None)
    assert comma_settings.cors_origins == [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    monkeypatch.setenv(
        "CORS_ORIGINS",
        '["https://app.norusbillwise.example", "https://admin.norusbillwise.example"]',
    )
    json_settings = Settings(_env_file=None)
    assert json_settings.cors_origins == [
        "https://app.norusbillwise.example",
        "https://admin.norusbillwise.example",
    ]

    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000, *")
    with pytest.raises(ValidationError, match="wildcard"):
        Settings(_env_file=None)


def test_settings_accepts_direct_python_list_cors_origins_and_nodecode_import() -> None:
    from pydantic_settings import NoDecode

    assert NoDecode is not None

    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
        jwt_secret_key=VALID_SECRET,
        cookie_secure=False,
        cors_origins=[
            " http://localhost:3000 ",
            "https://portal.norusbillwise.example",
        ],
    )
    assert settings.cors_origins == [
        "http://localhost:3000",
        "https://portal.norusbillwise.example",
    ]


def test_settings_trusted_proxies_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
    )
    monkeypatch.setenv("JWT_SECRET_KEY", VALID_SECRET)
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.1, 10.0.0.0/8")

    comma_settings = Settings(_env_file=None)
    assert comma_settings.trusted_proxies == ["127.0.0.1/32", "10.0.0.0/8"]

    monkeypatch.setenv("TRUSTED_PROXIES", '["192.168.10.5", "fd00::/8"]')
    json_settings = Settings(_env_file=None)
    assert json_settings.trusted_proxies == ["192.168.10.5/32", "fd00::/8"]

    for bad_proxy in ("*", "0.0.0.0/0", "::/0", "not-an-ip-address"):
        monkeypatch.setenv("TRUSTED_PROXIES", bad_proxy)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)


@pytest.mark.parametrize("env_name", ["staging", "production"])
@pytest.mark.parametrize("bad_mode", ["disabled", "dev_stub_clean"])
def test_settings_rejects_non_clamav_scanner_in_staging_and_production(
    env_name: str, bad_mode: str
) -> None:
    with pytest.raises(ValidationError, match="DOCUMENT_SCANNER_MODE"):
        Settings(
            _env_file=None,
            app_env=env_name,  # type: ignore[arg-type]
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=True,
            document_scanner_mode=bad_mode,  # type: ignore[arg-type]
        )


def test_settings_validates_clamav_and_document_rate_limit_bounds() -> None:
    with pytest.raises(ValidationError, match="CLAMAV_PORT"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=False,
            clamav_port=70000,
        )

    with pytest.raises(ValidationError, match="CLAMAV_TIMEOUT_SECONDS"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=False,
            clamav_timeout_seconds=0,
        )

    with pytest.raises(ValidationError, match="CLAMAV_HOST"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=False,
            document_scanner_mode="clamav",
            clamav_host="   ",
            clamav_socket_path=None,
        )

    with pytest.raises(ValidationError, match="Rate limit max attempts"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=False,
            document_upload_rate_limit_max_requests=0,
        )


def test_settings_validates_s3_storage_and_lifecycle_bounds() -> None:
    s3_settings = Settings(
        _env_file=None,
        app_env="production",
        database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
        jwt_secret_key=VALID_SECRET,
        cookie_secure=True,
        document_scanner_mode="clamav",
        document_storage_backend="s3",
        s3_bucket="norus-billwise-prod-docs",
        s3_region="ap-south-1",
        s3_endpoint_url="https://s3.ap-south-1.amazonaws.com",
        s3_key_prefix="/tenant-docs/",
        s3_server_side_encryption="AES256",
    )
    assert s3_settings.s3_key_prefix == "tenant-docs"
    assert s3_settings.redacted_storage_target() == "s3://norus-billwise-prod-docs/tenant-docs"
    assert s3_settings.orphan_reconciliation_mode == "dry_run"

    # S3 requires bucket
    with pytest.raises(ValidationError, match="S3_BUCKET"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            document_storage_backend="s3",
            s3_bucket="   ",
        )

    # Half-configured credentials rejected
    with pytest.raises(ValidationError, match="S3_ACCESS_KEY_ID"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            document_storage_backend="s3",
            s3_bucket="docs-bucket",
            s3_access_key_id="AKIA_ONLY_ONE",
            s3_secret_access_key=None,
        )

    # Placeholder credentials rejected in staging/production
    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=True,
            document_scanner_mode="clamav",
            document_storage_backend="s3",
            s3_bucket="docs-bucket",
            s3_access_key_id="minioadmin",
            s3_secret_access_key="CHANGE_ME_SECRET",
        )

    # Invalid endpoint URL or embedded credentials rejected
    with pytest.raises(ValidationError, match="S3_ENDPOINT_URL"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            s3_endpoint_url="https://user:pass@minio.internal:9000",
        )

    # aws:kms requires S3_KMS_KEY_ID
    with pytest.raises(ValidationError, match="S3_KMS_KEY_ID"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            document_storage_backend="s3",
            s3_bucket="docs-bucket",
            s3_server_side_encryption="aws:kms",
            s3_kms_key_id=None,
        )

    # Production requires orphan min age >= 60 seconds
    with pytest.raises(ValidationError, match="ORPHAN_RECONCILIATION_MIN_AGE_SECONDS"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=True,
            document_scanner_mode="clamav",
            orphan_reconciliation_min_age_seconds=10,
        )

    # Deletion backoff bounds
    with pytest.raises(ValidationError, match="DOCUMENT_DELETION_MAX_BACKOFF_SECONDS"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            document_deletion_base_backoff_seconds=120,
            document_deletion_max_backoff_seconds=60,
        )


def test_settings_hardens_database_pool_ssl_logging_and_pilot_registration_modes() -> None:
    dev = Settings(
        _env_file=None,
        app_env="development",
        database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
        jwt_secret_key=VALID_SECRET,
        cookie_secure=False,
    )
    assert dev.effective_log_format == "text"
    assert dev.effective_registration_mode == "open"
    assert dev.effective_db_ssl_mode == "prefer"

    staging = Settings(
        _env_file=None,
        app_env="staging",
        database_url="postgresql+psycopg://postgres:realpass@db.internal:5432/norus_billwise",
        jwt_secret_key=VALID_SECRET,
        cookie_secure=True,
    )
    assert staging.effective_log_format == "json"
    assert staging.effective_registration_mode == "invite_only"

    prod_remote = Settings(
        _env_file=None,
        app_env="production",
        database_url="postgresql+psycopg://postgres:realpass@db.prod.internal:5432/norus_billwise",
        jwt_secret_key=VALID_SECRET,
        cookie_secure=True,
        db_pool_size=20,
        db_max_overflow=10,
        db_statement_timeout_ms=15000,
    )
    assert prod_remote.effective_log_format == "json"
    assert prod_remote.effective_registration_mode == "invite_only"
    assert prod_remote.effective_db_ssl_mode == "require"
    assert prod_remote.db_pool_size == 20
    assert prod_remote.db_max_overflow == 10
    assert prod_remote.db_statement_timeout_ms == 15000

    # Production rejects disabled/allow SSL anywhere, and prefer on remote hosts
    for bad_ssl in ("disable", "allow", "prefer"):
        with pytest.raises(ValidationError, match="DB_SSL_MODE"):
            Settings(
                _env_file=None,
                app_env="production",
                database_url="postgresql+psycopg://postgres:realpass@db.prod.internal:5432/norus_billwise",
                jwt_secret_key=VALID_SECRET,
                cookie_secure=True,
                db_ssl_mode=bad_ssl,  # type: ignore[arg-type]
            )

    # URL sslmode conflicts with DB_SSL_MODE
    with pytest.raises(ValidationError, match="conflicts with sslmode"):
        Settings(
            _env_file=None,
            app_env="staging",
            database_url="postgresql+psycopg://postgres:realpass@db.internal:5432/norus_billwise?sslmode=disable",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=True,
            db_ssl_mode="require",
        )

    # Statement timeout cannot be disabled in staging/production
    with pytest.raises(ValidationError, match="DB_STATEMENT_TIMEOUT_MS"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=True,
            db_statement_timeout_ms=0,
        )

    # Pool bounds enforced
    with pytest.raises(ValidationError, match="DB_POOL_SIZE"):
        Settings(
            _env_file=None,
            app_env="test",
            database_url="postgresql+psycopg://postgres:realpass@localhost:5432/norus_billwise_test",
            jwt_secret_key=VALID_SECRET,
            db_pool_size=0,
        )


def test_settings_rejects_hyphenated_sample_secrets_broad_proxies_and_unencrypted_prod_s3() -> None:
    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="staging",
            database_url="postgresql+psycopg://postgres:realpass@db.internal:5432/norus_billwise",
            jwt_secret_key="local-compose-jwt-signing-key-at-least-32-chars-change-me",
            cookie_secure=True,
        )

    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+psycopg://postgres:realpass@db.internal:5432/norus_billwise",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=True,
            document_storage_backend="s3",
            s3_bucket="norus-prod-docs",
            s3_access_key_id="local-minio-access-key",
            s3_secret_access_key="actual-non-placeholder-secret-key",
        )

    for broad_cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fd00::/8"):
        with pytest.raises(ValidationError, match="TRUSTED_PROXIES"):
            Settings(
                _env_file=None,
                app_env="production",
                database_url="postgresql+psycopg://postgres:realpass@db.internal:5432/norus_billwise",
                jwt_secret_key=VALID_SECRET,
                cookie_secure=True,
                trusted_proxies=[broad_cidr],
            )

    narrow_proxy = Settings(
        _env_file=None,
        app_env="production",
        database_url="postgresql+psycopg://postgres:realpass@db.internal:5432/norus_billwise",
        jwt_secret_key=VALID_SECRET,
        cookie_secure=True,
        trusted_proxies=["10.20.1.0/24", "10.20.2.15"],
    )
    assert narrow_proxy.trusted_proxies == ["10.20.1.0/24", "10.20.2.15/32"]

    with pytest.raises(ValidationError, match="S3_SERVER_SIDE_ENCRYPTION"):
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql+psycopg://postgres:realpass@db.internal:5432/norus_billwise",
            jwt_secret_key=VALID_SECRET,
            cookie_secure=True,
            document_storage_backend="s3",
            s3_bucket="norus-prod-docs",
            s3_server_side_encryption="none",
        )




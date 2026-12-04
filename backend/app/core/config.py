from __future__ import annotations

import ipaddress
import json
import re
from functools import lru_cache
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ALLOWED_SSL_MODES = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_PLACEHOLDER_PATTERNS = (
    "CHANGEME",
    "REPLACEWITH",
    "LOCALCOMPOSE",
    "LOCALMINIO",
)
_EXACT_SAMPLE_SECRETS = frozenset({"MINIOADMIN", "POSTGRES", "PASSWORD", "SECRET"})


def _contains_placeholder_secret(value: str) -> bool:
    compact = re.sub(r"[\s_-]+", "", value.strip().upper())
    if not compact:
        return False
    if compact in _EXACT_SAMPLE_SECRETS:
        return True
    return any(pattern in compact for pattern in _PLACEHOLDER_PATTERNS)


def _parse_string_list(value: Any, *, field_name: str) -> list[str]:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            if not isinstance(parsed, list):
                raise ValueError(f"{field_name} JSON value must be a list of strings.")
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [item.strip() for item in stripped.split(",") if item.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError(f"{field_name} must be a comma-separated string or list of strings.")


class Settings(BaseSettings):
    """Environment-driven configuration for NORUS BILLWISE backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "NORUS BILLWISE API"
    app_env: Literal["development", "test", "staging", "production"] = "development"
    api_v1_prefix: str = "/api/v1"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["auto", "json", "text"] = "auto"

    database_url: str = Field(
        ...,
        description="PostgreSQL SQLAlchemy connection URL (postgresql+psycopg://...)",
    )
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout_seconds: int = 30
    db_pool_recycle_seconds: int = 1800
    db_statement_timeout_ms: int = 30000
    db_ssl_mode: Literal[
        "auto", "disable", "allow", "prefer", "require", "verify-ca", "verify-full"
    ] = "auto"

    jwt_secret_key: SecretStr = Field(
        ...,
        description="Signing secret for short-lived access cookies (min 32 chars).",
    )
    cookie_secure: bool = Field(
        default=True,
        description="Set Secure attribute on auth/CSRF cookies (required true in staging/production).",
    )
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"],
        description="Explicit allowed browser origins; '*' is prohibited when credentials are enabled.",
    )
    trusted_proxies: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description=(
            "Explicit trusted reverse-proxy IPs or CIDR ranges permitted to supply "
            "X-Forwarded-For. Empty disables forwarded-header trust."
        ),
    )
    registration_mode: Literal["auto", "open", "invite_only"] = "auto"
    pilot_invitation_expire_hours: int = 72
    document_storage_backend: Literal["local", "s3"] = "local"
    document_storage_root: str = "./var/documents"
    s3_bucket: str | None = None
    s3_region: str = "ap-south-1"
    s3_endpoint_url: str | None = None
    s3_key_prefix: str = ""
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_use_path_style: bool = False
    s3_server_side_encryption: Literal["AES256", "aws:kms", "none"] = "AES256"
    s3_kms_key_id: str | None = None
    s3_connect_timeout_seconds: float = 5.0
    s3_read_timeout_seconds: float = 30.0
    s3_max_attempts: int = 3

    document_deletion_max_attempts: int = 5
    document_deletion_base_backoff_seconds: int = 30
    document_deletion_max_backoff_seconds: int = 3600
    document_deletion_lease_seconds: int = 300
    document_deletion_batch_size: int = 50

    orphan_reconciliation_mode: Literal["dry_run", "cleanup"] = "dry_run"
    orphan_reconciliation_min_age_seconds: int = 3600
    orphan_reconciliation_batch_size: int = 500

    document_scanner_mode: Literal["clamav", "dev_stub_clean", "disabled"] = "clamav"
    clamav_host: str = "127.0.0.1"
    clamav_port: int = 3310
    clamav_socket_path: str | None = None
    clamav_timeout_seconds: float = 10.0

    db_echo: bool = False
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 14
    invitation_expire_hours: int = 72
    jwt_issuer: str = "norus-billwise-api"
    jwt_audience: str = "norus-billwise-app"
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = 60
    login_rate_limit_max_attempts: int = 10
    register_rate_limit_max_attempts: int = 10
    refresh_rate_limit_max_attempts: int = 30
    document_rate_limit_window_seconds: int = 60
    document_upload_rate_limit_max_requests: int = 30
    document_upload_workspace_rate_limit_max_requests: int = 20
    document_stream_rate_limit_max_requests: int = 120
    document_stream_workspace_rate_limit_max_requests: int = 60

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        return _parse_string_list(value, field_name="CORS_ORIGINS")

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def parse_trusted_proxies(cls, value: Any) -> list[str]:
        return _parse_string_list(value, field_name="TRUSTED_PROXIES")

    @model_validator(mode="after")
    def validate_security_and_database(self) -> Settings:
        db_url = self.database_url.strip()
        if not (
            db_url.startswith("postgresql+psycopg://")
            or db_url.startswith("postgresql://")
        ):
            raise ValueError(
                "DATABASE_URL must use PostgreSQL (postgresql+psycopg://... or postgresql://...)."
            )

        parsed_db = urlparse(db_url)
        db_host = (parsed_db.hostname or "").lower()
        query_params = parse_qs(parsed_db.query)
        url_ssl_values = [val.strip().lower() for val in query_params.get("sslmode", []) if val.strip()]
        if len(set(url_ssl_values)) > 1:
            raise ValueError("DATABASE_URL contains conflicting sslmode query parameters.")
        url_ssl_mode = url_ssl_values[0] if url_ssl_values else None
        if url_ssl_mode is not None and url_ssl_mode not in _ALLOWED_SSL_MODES:
            raise ValueError(
                "DATABASE_URL sslmode must be one of disable, allow, prefer, require, verify-ca, or verify-full."
            )
        if (
            self.db_ssl_mode != "auto"
            and url_ssl_mode is not None
            and url_ssl_mode != self.db_ssl_mode
        ):
            raise ValueError(
                "DB_SSL_MODE conflicts with sslmode query parameter in DATABASE_URL."
            )

        if not (1 <= self.db_pool_size <= 100):
            raise ValueError("DB_POOL_SIZE must be between 1 and 100.")
        if not (0 <= self.db_max_overflow <= 100):
            raise ValueError("DB_MAX_OVERFLOW must be between 0 and 100.")
        if not (1 <= self.db_pool_timeout_seconds <= 120):
            raise ValueError("DB_POOL_TIMEOUT_SECONDS must be between 1 and 120.")
        if not (60 <= self.db_pool_recycle_seconds <= 86400):
            raise ValueError("DB_POOL_RECYCLE_SECONDS must be between 60 and 86400.")
        if self.db_statement_timeout_ms != 0 and not (
            1000 <= self.db_statement_timeout_ms <= 600000
        ):
            raise ValueError(
                "DB_STATEMENT_TIMEOUT_MS must be 0 or between 1000 and 600000 milliseconds."
            )

        if not (1 <= self.pilot_invitation_expire_hours <= 720):
            raise ValueError("PILOT_INVITATION_EXPIRE_HOURS must be between 1 and 720.")

        if not self.api_v1_prefix.startswith("/"):
            raise ValueError("API_V1_PREFIX must begin with '/'.")

        if not self.document_storage_root.strip():
            raise ValueError("DOCUMENT_STORAGE_ROOT cannot be blank.")
        self.document_storage_root = self.document_storage_root.strip()

        if self.s3_bucket is not None:
            if "\x00" in self.s3_bucket:
                raise ValueError("S3_BUCKET contains invalid NUL characters.")
            self.s3_bucket = self.s3_bucket.strip() or None
        if "\x00" in self.s3_region:
            raise ValueError("S3_REGION contains invalid NUL characters.")
        self.s3_region = self.s3_region.strip()

        if self.s3_endpoint_url is not None:
            if "\x00" in self.s3_endpoint_url:
                raise ValueError("S3_ENDPOINT_URL contains invalid NUL characters.")
            cleaned_endpoint = self.s3_endpoint_url.strip()
            self.s3_endpoint_url = cleaned_endpoint or None
            if self.s3_endpoint_url is not None:
                parsed_endpoint = urlparse(self.s3_endpoint_url)
                if (
                    parsed_endpoint.scheme.lower() not in {"http", "https"}
                    or not parsed_endpoint.hostname
                    or parsed_endpoint.username is not None
                    or parsed_endpoint.password is not None
                ):
                    raise ValueError(
                        "S3_ENDPOINT_URL must be a valid http:// or https:// URL without embedded credentials."
                    )

        if "\x00" in self.s3_key_prefix or "\\" in self.s3_key_prefix:
            raise ValueError("S3_KEY_PREFIX contains invalid path characters.")
        cleaned_prefix = self.s3_key_prefix.strip().strip("/")
        if cleaned_prefix:
            segments = cleaned_prefix.split("/")
            if any(seg in {"", ".", ".."} for seg in segments):
                raise ValueError("S3_KEY_PREFIX cannot contain empty, '.', or '..' segments.")
        self.s3_key_prefix = cleaned_prefix

        if self.s3_kms_key_id is not None:
            if "\x00" in self.s3_kms_key_id:
                raise ValueError("S3_KMS_KEY_ID contains invalid NUL characters.")
            self.s3_kms_key_id = self.s3_kms_key_id.strip() or None

        access_val = (
            self.s3_access_key_id.get_secret_value().strip()
            if self.s3_access_key_id is not None
            else ""
        )
        secret_val = (
            self.s3_secret_access_key.get_secret_value().strip()
            if self.s3_secret_access_key is not None
            else ""
        )
        if bool(access_val) != bool(secret_val):
            raise ValueError(
                "S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY must either both be provided or both be omitted (for IAM role auth)."
            )
        if not access_val:
            self.s3_access_key_id = None
            self.s3_secret_access_key = None

        if self.s3_connect_timeout_seconds <= 0 or self.s3_connect_timeout_seconds > 60:
            raise ValueError("S3_CONNECT_TIMEOUT_SECONDS must be > 0 and <= 60.")
        if self.s3_read_timeout_seconds <= 0 or self.s3_read_timeout_seconds > 300:
            raise ValueError("S3_READ_TIMEOUT_SECONDS must be > 0 and <= 300.")
        if not (1 <= self.s3_max_attempts <= 10):
            raise ValueError("S3_MAX_ATTEMPTS must be between 1 and 10.")

        if self.document_storage_backend == "s3":
            if not self.s3_bucket:
                raise ValueError(
                    "S3_BUCKET is required when DOCUMENT_STORAGE_BACKEND is 's3'."
                )
            if "/" in self.s3_bucket or "\\" in self.s3_bucket or ".." in self.s3_bucket or any(ch.isspace() for ch in self.s3_bucket):
                raise ValueError("S3_BUCKET contains invalid bucket name characters.")
            if not self.s3_region:
                raise ValueError(
                    "S3_REGION is required when DOCUMENT_STORAGE_BACKEND is 's3'."
                )
            if self.s3_server_side_encryption == "aws:kms" and not self.s3_kms_key_id:
                raise ValueError(
                    "S3_KMS_KEY_ID is required when S3_SERVER_SIDE_ENCRYPTION is 'aws:kms'."
                )

        if not (1 <= self.document_deletion_max_attempts <= 50):
            raise ValueError("DOCUMENT_DELETION_MAX_ATTEMPTS must be between 1 and 50.")
        if not (1 <= self.document_deletion_base_backoff_seconds <= 3600):
            raise ValueError(
                "DOCUMENT_DELETION_BASE_BACKOFF_SECONDS must be between 1 and 3600."
            )
        if (
            self.document_deletion_max_backoff_seconds < self.document_deletion_base_backoff_seconds
            or self.document_deletion_max_backoff_seconds > 86400
        ):
            raise ValueError(
                "DOCUMENT_DELETION_MAX_BACKOFF_SECONDS must be >= DOCUMENT_DELETION_BASE_BACKOFF_SECONDS and <= 86400."
            )
        if not (10 <= self.document_deletion_lease_seconds <= 3600):
            raise ValueError("DOCUMENT_DELETION_LEASE_SECONDS must be between 10 and 3600.")
        if not (1 <= self.document_deletion_batch_size <= 500):
            raise ValueError("DOCUMENT_DELETION_BATCH_SIZE must be between 1 and 500.")
        if self.orphan_reconciliation_min_age_seconds < 1 or self.orphan_reconciliation_min_age_seconds > 31536000:
            raise ValueError(
                "ORPHAN_RECONCILIATION_MIN_AGE_SECONDS must be between 1 and 31536000."
            )
        if not (1 <= self.orphan_reconciliation_batch_size <= 5000):
            raise ValueError(
                "ORPHAN_RECONCILIATION_BATCH_SIZE must be between 1 and 5000."
            )

        if "\x00" in self.clamav_host:
            raise ValueError("CLAMAV_HOST contains invalid NUL characters.")
        self.clamav_host = self.clamav_host.strip()

        if self.clamav_socket_path is not None:
            if "\x00" in self.clamav_socket_path:
                raise ValueError("CLAMAV_SOCKET_PATH contains invalid NUL characters.")
            cleaned_socket = self.clamav_socket_path.strip()
            self.clamav_socket_path = cleaned_socket or None

        if self.document_scanner_mode == "clamav" and not self.clamav_socket_path and not self.clamav_host:
            raise ValueError(
                "CLAMAV_HOST cannot be blank when DOCUMENT_SCANNER_MODE is 'clamav' without CLAMAV_SOCKET_PATH."
            )

        if not (1 <= self.clamav_port <= 65535):
            raise ValueError("CLAMAV_PORT must be between 1 and 65535.")

        if self.clamav_timeout_seconds <= 0 or self.clamav_timeout_seconds > 120:
            raise ValueError("CLAMAV_TIMEOUT_SECONDS must be > 0 and <= 120.")

        if self.access_token_expire_minutes < 1:
            raise ValueError("ACCESS_TOKEN_EXPIRE_MINUTES must be at least 1.")

        if self.refresh_token_expire_days < 1:
            raise ValueError("REFRESH_TOKEN_EXPIRE_DAYS must be at least 1.")

        if self.invitation_expire_hours < 1:
            raise ValueError("INVITATION_EXPIRE_HOURS must be at least 1.")

        if self.rate_limit_window_seconds < 1 or self.document_rate_limit_window_seconds < 1:
            raise ValueError("RATE_LIMIT_WINDOW_SECONDS must be at least 1.")

        if (
            self.login_rate_limit_max_attempts < 1
            or self.register_rate_limit_max_attempts < 1
            or self.refresh_rate_limit_max_attempts < 1
            or self.document_upload_rate_limit_max_requests < 1
            or self.document_upload_workspace_rate_limit_max_requests < 1
            or self.document_stream_rate_limit_max_requests < 1
            or self.document_stream_workspace_rate_limit_max_requests < 1
        ):
            raise ValueError("Rate limit max attempts must be at least 1.")

        for origin in self.cors_origins:
            if origin.strip() == "*":
                raise ValueError(
                    "CORS_ORIGINS cannot include wildcard '*' when cookie credentials are enabled."
                )

        normalized_proxies: list[str] = []
        parsed_proxy_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for raw_proxy in self.trusted_proxies:
            cleaned = raw_proxy.strip()
            if not cleaned:
                continue
            if cleaned == "*":
                raise ValueError(
                    "TRUSTED_PROXIES cannot use wildcard '*'; specify explicit proxy IPs or CIDRs."
                )
            try:
                network = ipaddress.ip_network(cleaned, strict=False)
            except ValueError as exc:
                raise ValueError(
                    f"TRUSTED_PROXIES contains invalid IP or CIDR {cleaned!r}."
                ) from exc
            if network.prefixlen == 0:
                raise ValueError(
                    "TRUSTED_PROXIES cannot use overly broad default routes (0.0.0.0/0 or ::/0)."
                )
            parsed_proxy_networks.append(network)
            normalized_proxies.append(str(network))
        self.trusted_proxies = normalized_proxies

        secret_value = self.jwt_secret_key.get_secret_value().strip()
        if len(secret_value) < 32:
            raise ValueError(
                "JWT_SECRET_KEY must be at least 32 characters long."
            )

        if self.app_env in {"staging", "production"}:
            if not self.cookie_secure:
                raise ValueError(
                    "COOKIE_SECURE must be true in staging and production environments."
                )
            if self.document_scanner_mode != "clamav":
                raise ValueError(
                    "DOCUMENT_SCANNER_MODE must be 'clamav' in staging and production environments."
                )
            if self.orphan_reconciliation_min_age_seconds < 60:
                raise ValueError(
                    "ORPHAN_RECONCILIATION_MIN_AGE_SECONDS must be at least 60 in staging and production environments."
                )
            if self.db_statement_timeout_ms == 0:
                raise ValueError(
                    "DB_STATEMENT_TIMEOUT_MS cannot be disabled (0) in staging and production environments."
                )
            for proxy_net in parsed_proxy_networks:
                if (
                    isinstance(proxy_net, ipaddress.IPv4Network)
                    and (
                        proxy_net.prefixlen < 16
                        or proxy_net == ipaddress.IPv4Network("192.168.0.0/16")
                    )
                ) or (
                    isinstance(proxy_net, ipaddress.IPv6Network)
                    and proxy_net.prefixlen < 32
                ):
                    raise ValueError(
                        "TRUSTED_PROXIES cannot use broad CIDR ranges in staging or production; specify explicit proxy IPs or narrow subnets."
                    )
            if _contains_placeholder_secret(secret_value):
                raise ValueError(
                    "JWT_SECRET_KEY cannot use a placeholder value in staging or production."
                )
            if _contains_placeholder_secret(access_val) or _contains_placeholder_secret(secret_val):
                raise ValueError(
                    "S3 credentials cannot use placeholder values in staging or production."
                )
            if parsed_db.password and _contains_placeholder_secret(parsed_db.password):
                raise ValueError(
                    "DATABASE_URL cannot use a placeholder password in staging or production."
                )

        if self.app_env == "production":
            if (
                self.document_storage_backend == "s3"
                and self.s3_server_side_encryption == "none"
            ):
                raise ValueError(
                    "S3_SERVER_SIDE_ENCRYPTION cannot be 'none' in production environments."
                )
            explicit_ssl = url_ssl_mode or (
                None if self.db_ssl_mode == "auto" else self.db_ssl_mode
            )
            if explicit_ssl in {"disable", "allow"}:
                raise ValueError(
                    "DB_SSL_MODE cannot be 'disable' or 'allow' in production environments."
                )
            if db_host not in _LOOPBACK_HOSTS and explicit_ssl == "prefer":
                raise ValueError(
                    "Remote PostgreSQL connections in production require DB_SSL_MODE to be 'require', 'verify-ca', or 'verify-full'."
                )

        return self

    @property
    def effective_log_format(self) -> Literal["json", "text"]:
        if self.log_format == "auto":
            return "json" if self.app_env in {"staging", "production"} else "text"
        return self.log_format

    @property
    def effective_registration_mode(self) -> Literal["open", "invite_only"]:
        if self.registration_mode == "auto":
            return "invite_only" if self.app_env in {"staging", "production"} else "open"
        return self.registration_mode

    @property
    def effective_db_ssl_mode(
        self,
    ) -> Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]:
        parsed_db = urlparse(self.database_url.strip())
        query_params = parse_qs(parsed_db.query)
        url_ssl_values = [val.strip().lower() for val in query_params.get("sslmode", []) if val.strip()]
        if url_ssl_values:
            return url_ssl_values[0]  # type: ignore[return-value]
        if self.db_ssl_mode != "auto":
            return self.db_ssl_mode
        db_host = (parsed_db.hostname or "").lower()
        if self.app_env == "production" and db_host not in _LOOPBACK_HOSTS:
            return "require"
        return "prefer"

    def redacted_database_target(self) -> str:
        """Return database host/name without exposing credentials."""
        parsed = urlparse(self.database_url)
        host = parsed.hostname or "unknown-host"
        port = f":{parsed.port}" if parsed.port else ""
        db_name = parsed.path.lstrip("/") or "unknown-db"
        return f"{parsed.scheme}://{host}{port}/{db_name}"

    def redacted_storage_target(self) -> str:
        """Return active storage backend target without exposing secrets or local paths."""
        if self.document_storage_backend == "s3":
            prefix = f"/{self.s3_key_prefix}" if self.s3_key_prefix else ""
            return f"s3://{self.s3_bucket or 'unconfigured'}{prefix}"
        return "local"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached application settings loaded from environment / .env."""
    return Settings()  # type: ignore[call-arg]

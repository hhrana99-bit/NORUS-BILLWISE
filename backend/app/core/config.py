from __future__ import annotations

import ipaddress
import json
from functools import lru_cache
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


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

    database_url: str = Field(
        ...,
        description="PostgreSQL SQLAlchemy connection URL (postgresql+psycopg://...)",
    )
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
    document_storage_root: str = "./var/documents"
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

        if not self.api_v1_prefix.startswith("/"):
            raise ValueError("API_V1_PREFIX must begin with '/'.")

        if not self.document_storage_root.strip():
            raise ValueError("DOCUMENT_STORAGE_ROOT cannot be blank.")
        self.document_storage_root = self.document_storage_root.strip()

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
            if "CHANGE_ME" in secret_value.upper():
                raise ValueError(
                    "JWT_SECRET_KEY cannot use a placeholder value in staging or production."
                )
            parsed = urlparse(db_url)
            if parsed.password and "CHANGE_ME" in parsed.password.upper():
                raise ValueError(
                    "DATABASE_URL cannot use a placeholder password in staging or production."
                )

        return self

    def redacted_database_target(self) -> str:
        """Return database host/name without exposing credentials."""
        parsed = urlparse(self.database_url)
        host = parsed.hostname or "unknown-host"
        port = f":{parsed.port}" if parsed.port else ""
        db_name = parsed.path.lstrip("/") or "unknown-db"
        return f"{parsed.scheme}://{host}{port}/{db_name}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached application settings loaded from environment / .env."""
    return Settings()  # type: ignore[call-arg]

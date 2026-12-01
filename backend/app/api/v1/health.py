from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1.documents import get_document_scanner, get_document_storage
from app.core.config import Settings
from app.core.deps import get_app_settings
from app.core.errors import AppError
from app.db.session import get_db
from app.schemas.base import HealthResponse, ReadyResponse
from app.services.scanner_service import ClamAVDocumentScanner, DocumentScanner
from app.services.storage_service import DocumentStorage, StorageUnavailableError

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    response_model_by_alias=True,
    summary="Application liveness check",
)
def health_check(request: Request) -> HealthResponse:
    """Confirm the FastAPI process is running without touching external services."""
    settings: Settings = request.app.state.settings
    return HealthResponse(
        status="ok",
        service="norus-billwise-api",
        environment=settings.app_env,
    )


@router.get(
    "/ready",
    response_model=ReadyResponse,
    response_model_by_alias=True,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadyResponse}},
    summary="Dependency readiness check (PostgreSQL, ClamAV, and document storage)",
)
def readiness_check(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
    storage: DocumentStorage = Depends(get_document_storage),
    scanner: DocumentScanner | None = Depends(get_document_scanner),
) -> ReadyResponse | JSONResponse:
    """Verify PostgreSQL, malware scanner, and storage readiness without leaking secrets or writing objects."""
    failures: list[str] = []

    db_status = "connected"
    try:
        db.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError):
        db_status = "unreachable"
        failures.append("Database readiness check failed.")
        logger.warning("Readiness check failed: database unreachable.")

    scanner_status: str
    ping_fn = getattr(scanner, "ping", None)
    if settings.app_env in {"staging", "production"} and (
        settings.document_scanner_mode != "clamav" or not callable(ping_fn)
    ):
        scanner_status = "unavailable"
        failures.append("Malware scanner is not configured.")
        logger.warning("Readiness check failed: clamav scanner not active in protected env.")
    elif callable(ping_fn):
        ping_timeout = min(float(settings.clamav_timeout_seconds), 3.0)
        try:
            is_healthy = bool(ping_fn(timeout_seconds=ping_timeout))
        except TypeError:
            is_healthy = bool(ping_fn())
        except Exception as exc:
            is_healthy = False
            logger.warning(
                "Readiness check failed: scanner probe error type=%s",
                type(exc).__name__,
            )
        if is_healthy:
            scanner_status = "connected"
        else:
            scanner_status = "unreachable"
            failures.append("Malware scanner readiness check failed.")
    elif isinstance(scanner, ClamAVDocumentScanner):
        scanner_status = "unreachable"
        failures.append("Malware scanner readiness check failed.")
    elif settings.document_scanner_mode == "dev_stub_clean" and scanner is not None:
        scanner_status = "stub"
    else:
        scanner_status = "disabled"

    storage_status = "accessible"
    try:
        storage.check_ready()
    except (StorageUnavailableError, AppError, OSError) as exc:
        storage_status = "unreachable"
        failures.append("Document storage readiness check failed.")
        logger.warning(
            "Readiness check failed: storage unreachable type=%s",
            type(exc).__name__,
        )
    except Exception as exc:
        storage_status = "unreachable"
        failures.append("Document storage readiness check failed.")
        logger.warning(
            "Readiness check failed: unexpected storage error type=%s",
            type(exc).__name__,
        )

    if failures:
        payload = ReadyResponse(
            status="unavailable",
            database=db_status,
            scanner=scanner_status,
            storage=storage_status,
            detail=" ".join(failures),
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(by_alias=True),
        )

    return ReadyResponse(
        status="ready",
        database=db_status,
        scanner=scanner_status,
        storage=storage_status,
    )

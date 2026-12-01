# NORUS BILLWISE Backend (`/backend`)

**Company:** NORUS AI  
**Product:** NORUS BILLWISE (*Beyond the World.*)  
**Current Milestone:** Task 004 — Production Infrastructure Foundation, Pilot Access Gate & Live Integration Readiness

---

## 1. Architecture Summary

This directory contains the portable Python FastAPI + PostgreSQL 16+ + SQLAlchemy 2.0 + Alembic backend.

### Package Layout

```text
backend/
├── .dockerignore
├── .env.example
├── Dockerfile                   # Multi-stage non-root image (API, Alembic migrate, deletion worker)
├── README.md
├── pyproject.toml
├── requirements.txt
├── alembic.ini
├── alembic/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       ├── 0001_initial_foundation.py
│       ├── 0002_org_invitations_and_rate_limits.py
│       ├── 0003_document_failed_scan_status.py
│       ├── 0004_doc_deletion_outbox.py
│       └── 0005_pilot_invitations.py
├── app/
│   ├── __init__.py
│   ├── main.py                  # FastAPI app factory + RequestIdMiddleware + CORS + error handlers
│   ├── maintenance.py           # Deletion worker, orphan reconciliation, and pilot-invite CLI
│   ├── api/v1/
│   │   ├── health.py            # GET /api/v1/health (liveness), GET /api/v1/ready (DB/ClamAV/storage)
│   │   ├── auth.py              # Cookie auth + pilot-gated register
│   │   ├── organizations.py     # Organizations CRUD & org invitations
│   │   ├── workspaces.py        # Workspaces, settings, memberships & audit-events
│   │   ├── suppliers.py         # Workspace-scoped vendor master
│   │   ├── documents.py         # Scanned multipart upload, CLEAN-only streaming, deletion outbox status
│   │   ├── invoices.py          # Invoices CRUD, Decimal GST reconciliation & duplicate warnings
│   │   ├── review.py            # /verify, /flag, /flags/{id}/resolve, /reopen, /review-history
│   │   └── reports.py           # KPI summary, monthly trends, exceptions & formula-safe CSV export
│   ├── core/
│   │   ├── config.py            # Pydantic BaseSettings, DB pool/SSL/timeout, registration & scanner guards
│   │   ├── cookies.py           # Auth/CSRF cookies + Origin/Referer allowlist helpers
│   │   ├── deps.py              # Cookie principal, CSRF, OrganizationContext, WorkspaceContext
│   │   ├── errors.py            # AppError & sanitized ErrorResponse handlers
│   │   ├── logging.py           # ContextVar requestId JSON/text logging + recursive secret/PII redaction
│   │   └── security.py          # Argon2id hashing, SHA-256 refresh digests, HS256 JWT, CSRF
│   ├── db/
│   │   ├── base.py              # DeclarativeBase + deterministic naming convention
│   │   └── session.py           # Pooled PostgreSQL engine (statement_timeout & sslmode), get_db
│   ├── models/                  # 19 SQLAlchemy 2.0 tables across tenancy, accounting, review
│   ├── schemas/                 # Strict camelCase ApiModel DTOs
│   └── services/                # Business rules decoupled from HTTP layer
└── tests/
    ├── conftest.py
    ├── test_config.py
    ├── test_schemas.py
    ├── test_health_and_app.py
    ├── test_logging.py
    ├── test_models.py
    ├── test_security.py
    ├── test_auth_and_tenancy.py
    ├── test_pilot_registration.py
    ├── test_suppliers.py
    ├── test_documents.py
    ├── test_storage_lifecycle.py
    ├── test_invoices.py
    ├── test_review.py
    ├── test_reports_and_audit.py
    └── test_migrations.py
```

---

## 2. Task 004 Hardening & Operations Reference

### Database Engine & SSL Hardening
- `DB_POOL_SIZE` (default `10`), `DB_MAX_OVERFLOW` (`20`), `DB_POOL_TIMEOUT_SECONDS` (`30`), `DB_POOL_RECYCLE_SECONDS` (`1800`), `DB_STATEMENT_TIMEOUT_MS` (`30000`; `0` rejected in `staging`/`production`).
- `DB_SSL_MODE` (`auto` | `disable` | `allow` | `prefer` | `require` | `verify-ca` | `verify-full`): validates consistency with any URL `?sslmode=...`, defaults remote production connections to `require`, and rejects `disable`/`allow` always and `prefer` on non-loopback hosts in `production`.

### Structured Operational Logging
- `LOG_FORMAT=auto` selects single-line JSON in `staging`/`production` and readable text in `development`/`test`.
- `RequestIdMiddleware` validates inbound `X-Request-ID`, propagates `requestId` via `contextvars` to all app/access logs, recursively redacts passwords/tokens/cookies/JWTs/pilot tokens/PG DSNs/storage keys, and suppresses tracebacks in `staging`/`production`.

### Dependency Readiness (`GET /api/v1/ready`)
- Verifies PostgreSQL (`SELECT 1`), `ClamAVDocumentScanner.ping()` (`zPING\0` -> `PONG\0`), and `DocumentStorage.check_ready()` (`head_bucket` for S3 without writing test objects; R/W/X directory access check for local filesystem). Returns `503` without leaking credentials, buckets, hosts, or paths.

### Controlled Pilot Registration Gate (`REGISTRATION_MODE`)
- `REGISTRATION_MODE=auto` resolves to `invite_only` in `staging`/`production` and `open` in `development`/`test`.
- `pilot_invitations` (`0005_pilot_invitations`) stores SHA-256 hashed single-use email-bound tokens checked with `SELECT ... FOR UPDATE` inside `register_user` and committed atomically with user/org/workspace creation.

### Maintenance & Operator CLI (`python -m app.maintenance`)

```bash
# Run polling deletion worker (graceful SIGTERM/SIGINT)
python -m app.maintenance run-deletion-worker --interval-seconds 30

# Pilot invitation lifecycle
python -m app.maintenance create-pilot-invite --email ca@firm.in --organization-name "Firm LLP" --issued-by ops-admin
python -m app.maintenance list-pilot-invites --include-inactive
python -m app.maintenance revoke-pilot-invite --email ca@firm.in

# Existing storage maintenance commands
python -m app.maintenance process-deletions
python -m app.maintenance deletion-status
python -m app.maintenance reconcile-storage --mode dry-run
```

---

## 3. Running Tests

```bash
cd backend
export TEST_DATABASE_URL="postgresql+psycopg://postgres:postgres@localhost:5432/norus_billwise_test"
export NORUS_ALLOW_DESTRUCTIVE_MIGRATION_TEST=1
export NORUS_REQUIRE_POSTGRES_TESTS=1
pytest -v -ra
```

> **Container Note:** In the AI Studio container without `pip`, `pytest`, PostgreSQL 16, `clamd`, or Docker daemon, only `python3 -m compileall` runs locally; `pytest`, Alembic migrations, and Docker Compose integration execute in GitHub Actions CI or a Docker host.

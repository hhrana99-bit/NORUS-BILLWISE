# STATUS — Project Progress

**Current Milestone:** Task 004.4 — CI Root-Cause Repair, Publication Hygiene & Regression Verification (fixing CI #40 on `82c6a7b8b48d306c1e8939a2f5b2ea67ca41adc9`)
**Status:** Local Task 004 + Task 004.2 + Task 004.4 corrective changes complete (operational logging routed exclusively to `stderr` so CLI `stdout` remains pure machine-readable JSON, single `_norus_managed` handler deduplication, narrow `.gitignore` exceptions so `deploy/.env.compose.example` and `backend/.env.example` publish cleanly without unignoring real `.env` files, CLI `stdout`/`stderr` & subprocess regression tests, plus Task 004 container/proxy/pilot-gate/readiness/DB hardening). Production deployment remains **NOT AUTHORIZED** pending CI verification, Docker Compose live-stack execution, TLS/managed secrets, and PostgreSQL backup/PITR provisioning.

---

## Completed Work in Task 004 – 004.4

1. **Containerization, Reverse Proxy & Staging Integration Stack (`backend/Dockerfile`, `Dockerfile.frontend`, `deploy/nginx/*`, `docker-compose.yml`, `deploy/.env.compose.example`, `deploy/minio/init-bucket.sh`, `.gitignore`)**
   - Built non-root multi-stage Dockerfiles for the Python 3.12 backend (shared by API, `alembic upgrade head`, and polling deletion worker with `healthcheck: disable: true`) and Node 22 -> Nginx 1.27 Alpine SPA proxy (`:8080`).
   - Configured Nginx `/api/` proxying (`client_max_body_size 16m`, `X-Request-ID` forwarding, timeouts, `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN` preserving FastAPI `Content-Security-Policy: sandbox` and `DocumentPreview` `<iframe sandbox="allow-same-origin">`), SPA security headers (`X-Frame-Options: DENY`, CSP `frame-ancestors 'none'`), configurable HSTS directive (`NGINX_HSTS_DIRECTIVE`), and explicit TLS termination boundary documentation.
   - Wired isolated staging/local `docker-compose.yml` across `postgres:16-alpine`, `clamav/clamav:stable` (persistent signature volume), `minio/minio` + `minio-init` (private bucket), `migrate`, `backend`, `worker` (`python -m app.maintenance run-deletion-worker`), and `frontend`.
   - Added explicit `.gitignore` exceptions (`!.env.example`, `!backend/.env.example`, `!deploy/.env.compose.example`) so non-secret example templates publish cleanly while `.env*` continues ignoring real environment/secret files.
2. **PostgreSQL Engine & Production Config Hardening (`backend/app/core/config.py`, `backend/app/db/session.py`, `backend/app/maintenance.py`, `backend/.env.example`)**
   - Added validated `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`, `DB_POOL_RECYCLE_SECONDS`, `DB_STATEMENT_TIMEOUT_MS` (cannot be `0` in `staging`/`production`), and `DB_SSL_MODE` (auto-defaults remote production hosts to `require`, rejects `disable`/`allow`, and enforces consistency with `DATABASE_URL` `?sslmode=...`).
3. **Production Demo Mode Hard Build Blocker (`vite.config.ts`, `tests/demoMode.test.ts`, `.github/workflows/ci.yml`)**
   - Replaced the warning-only check with `assertProductionDemoModeDisabled`, causing `npm run build` / `vite build` (`mode === 'production'`) to abort with a fatal error whenever effective `VITE_DEMO_MODE="true"` (with zero override env var), while keeping development mode and unit tests unaffected.
4. **Controlled Pilot Registration Gate (`backend/app/models/tenancy.py`, `backend/alembic/versions/0005_pilot_invitations.py`, `backend/app/services/pilot_invite_service.py`, `backend/app/services/auth_service.py`, `backend/app/schemas/auth.py`, `backend/app/api/v1/auth.py`, `backend/app/maintenance.py`, `src/services/apiClient.ts`, `src/components/auth/AuthScreen.tsx`)**
   - Added `REGISTRATION_MODE` (`auto` -> `invite_only` in `staging`/`production`, `open` in `development`/`test`), `pilot_invitations` table (`0005_pilot_invitations`) storing single-use expiring email-bound SHA-256 token digests, strict `allowed_organization_name` matching (rejecting missing/blank/mismatched organizations with `403 INVALID_PILOT_INVITE`), `SELECT ... FOR UPDATE` concurrency locking with atomic transaction rollback, CLI operator commands (`create-pilot-invite`, `list-pilot-invites`, `revoke-pilot-invite`), and optional `Pilot Invitation Token` field on `AuthScreen`.
5. **Structured `stderr` Operational Logging, CLI JSON Separation & Dependency Readiness (`backend/app/core/logging.py`, `backend/app/main.py`, `backend/app/services/scanner_service.py`, `backend/app/services/storage_service.py`, `backend/app/schemas/base.py`, `backend/app/api/v1/health.py`)**
   - Added `LOG_FORMAT` (`auto` -> `json` in `staging`/`production`, `text` in `development`/`test`), routed `configure_logging()` strictly to `sys.stderr` (keeping machine-readable CLI JSON exclusively on `sys.stdout`), preserved single `_norus_managed` handler deduplication, `RequestIdMiddleware` inbound `X-Request-ID` validation + `contextvars` correlation + HTTP access logs, recursive/regex redaction (`JWT`, Bearer tokens, cookies, pilot tokens, passwords, DSNs, storage keys), and traceback suppression in `staging`/`production`.
   - Extended `/api/v1/ready` (`ReadyResponse`) with bounded `ClamAVDocumentScanner.ping()` (`zPING\0` -> `PONG\0`) and `DocumentStorage.check_ready()` (`head_bucket` for S3 without writing test objects; R/W/X check for local root), failing closed (`503`) without leaking buckets, paths, hosts, or credentials.
6. **Honest Product Copy & Verification Suites (`index.html`, `metadata.json`, `src/components/auth/AuthScreen.tsx`, `backend/tests/*`, `deploy/integration/*`)**
   - Removed inaccurate `"AI-powered"` claims while keeping `"NORUS AI"`, `"NORUS BILLWISE"`, and `metadata.json` capabilities intact.
   - Added unit/API/concurrency/subprocess CLI tests (`test_logging.py`, `test_pilot_registration.py`, expanded `test_config.py`, `test_health_and_app.py`, `test_models.py`, `test_migrations.py`, `tests/demoMode.test.ts`) plus repeatable live-stack integration script `deploy/integration/verify_stack.py` and `deploy/integration/run-compose-e2e.sh`.

---

## Baseline History on `main` (`05ef8b257c56422dd3df16e5ed98e950ce781587` → `82c6a7b8b48d306c1e8939a2f5b2ea67ca41adc9`)

- **CI #39 / #40 (`87e632a9`, `82c6a7b8`):** `verify-frontend` `PASS`; `verify-backend` compiled and upgraded PostgreSQL 16 (`alembic upgrade head`), then failed in `pytest -v -ra` because `StreamHandler(sys.stdout)` contaminated CLI JSON `stdout` with `INFO` logs (fixed in Task 004.4).
- **CI #38 (`05ef8b257c56422dd3df16e5ed98e950ce781587`):** `PASS` — Frontend Node 22 + Backend Python 3.12 / PostgreSQL 16 migrations & `pytest -v -ra` all green (Task 002.9 Batch 2 + Task 002.9.3).
- **Task 003 (Read-Only Audit):** Completed comprehensive production readiness audit on `05ef8b25` identifying containerization, TLS/proxy headers, pilot registration gate, structured logging, dependency readiness, `VITE_DEMO_MODE` build guard, DB pool/SSL hardening, and backup/PITR requirements.
- **Task 002.9.1 – 002.9 Batch 2 (`c15f4b15` → `05ef8b25`):** Migration `0003` downgrade safety, ClamAV `zINSTREAM` scanning, `S3DocumentStorage` + `LocalFilesystemStorage`, `document_deletion_outbox` (`0004`), orphan reconciliation CLI, and CI #35/#38 fixes.
- **Task 001 – 002.8:** Frontend SPA, Auth/CSRF/RBAC, Suppliers Master, Invoices & `Decimal` GST Reconciliation, Mandatory Human Review (`/verify`, `/flag`, `/reopen`), Reports/CSV export, and temporary Demo Mode.

---

## Verification & Readiness Boundary

- **Executed Locally (Container):** `npm run lint`, `npm test` (`tests/*.test.ts`, 25/25), `npm run build`, real `VITE_DEMO_MODE=true npm run build` hard failure check, Python syntax compilation (`compileall`), and standalone stdlib execution of `app.core.logging` formatting/redaction/`stderr` handler checks + subprocess `stdout`/`stderr` separation check.
- **NOT RUN Locally (Blocked in AI Studio Container):** `pytest` backend suite (`pytest`, `fastapi`, `sqlalchemy`, `pydantic`, `alembic`, `boto3` not installed in container), live PostgreSQL 16 migrations (`0005_pilot_invitations`), and Docker Compose live-stack execution (`docker`, `clamd`, `minio`, `postgres` daemon unavailable in container).
- **Still Required Before Real Customer Pilot / Production:** Publish Task 004.4 fixes & confirm GitHub Actions CI green, run `bash deploy/integration/run-compose-e2e.sh` on a Docker host with live ClamAV + MinIO + PostgreSQL 16, provision TLS 1.2+ ingress & managed secrets, configure automated PostgreSQL backups + tested PITR restore drills, add monitoring/alerting, and add email verification/password-reset recovery.

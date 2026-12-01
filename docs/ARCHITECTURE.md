# ARCHITECTURE — NORUS BILLWISE

## 1. Frontend Architecture (`src/`)

The React 19 + TypeScript + Vite + Tailwind CSS v4 SPA follows a 4-layer client architecture wired to the Python FastAPI backend (with an explicit, default-off `VITE_DEMO_MODE` isolation path permitted **only** in non-production builds — `vite.config.ts` throws a build error if `VITE_DEMO_MODE="true"` during `vite build` / `mode === 'production'`):

1. **Domain Layer (`src/types/domain.ts`)**: Strongly typed interfaces for `Invoice`, `InvoiceLineItem`, `InvoiceFieldMeta`, `Supplier`, `WorkspaceSettings`, and `ActivityEvent`.
2. **Services & API Layer (`src/services/`)**: Pure TypeScript modules decoupled from React UI:
   - `apiClient.ts` & `apiMappers.ts`: Cookie/CSRF (`norus_csrf_token` -> `X-CSRF-Token`) HTTP client with single-flight `401` refresh recovery, canonical DTO mapping, pilot invitation token forwarding (`RegisterApiPayload.pilotInviteToken`), and a central `DEMO_MODE_API_BLOCKED` zero-`fetch` guard when `VITE_DEMO_MODE="true"`.
   - `demoDataService.ts`: Synthetic `.example` read-only workspace datasets for offline Demo Mode development previews.
   - `formatters.ts`, `invoiceService.ts`, `reportService.ts`, `storageService.ts`: INR (`en-IN`) formatting, duplicate & GST reconciliation helpers, whitespace/control-char-aware CSV neutralization, and browser-local UI preference storage (`localUiPrefs` only).
3. **State Layer (`src/state/WorkspaceContext.tsx`)**: Centralized reactive workspace store managing auth session hydration, workspace switching with monotonic cancellation guards, and mandatory human-review (`requireHumanReview = true`) interactions.
4. **Presentation Layer (`src/components/` & `src/pages/`)**: `AuthScreen` (sign in / pilot-token registration with honest manual-staging & GST reconciliation copy), responsive navigation shell (`Sidebar`, `TopBar`, `AppShell`), `UploadInvoiceModal`, `FlagInvoiceModal`, `DocumentPreview` (`CLEAN`-only sandboxed streaming with blocked status notices), and 6 SPA routes (`Dashboard`, `Invoices`, `Review Centre`, `Suppliers`, `Reports`, `Settings`).

## 2. Implemented Backend Architecture (`backend/app/`, through Task 004)

- **API Server, Proxy Integration & Observability (`main.py`, `core/logging.py`, `api/v1/health.py`):**
  - Python FastAPI modular monolith under `/api/v1` with pure ASGI `RequestIdMiddleware` (validating inbound `X-Request-ID` or generating `req_<hex>`, propagating via `contextvars`, logging HTTP access summaries), `DocumentUploadSizeLimitMiddleware` (`16 MiB` request body guard), trusted-proxy client IP validation, strict `Origin`/`Referer` + double-submit CSRF checks, and sanitized error envelopes (`500 INTERNAL_ERROR`).
  - `core/logging.py`: Emits single-line JSON in `staging`/`production` (human-readable text in `development`/`test`), recursively redacts passwords/tokens/cookies/JWTs/pilot tokens/DSN credentials/storage keys, and suppresses tracebacks in `staging`/`production`.
  - `/api/v1/health` (liveness) and `/api/v1/ready` (checking PostgreSQL `SELECT 1`, `ClamAVDocumentScanner.ping()` `zPING\0 -> PONG\0`, and `DocumentStorage.check_ready()` via S3 `head_bucket` or local R/W/X directory access without writing test objects or leaking buckets/paths/credentials).
- **Database, Engine Hardening & Migrations (`db/session.py`, `models/`, `alembic/`):**
  - Pooled SQLAlchemy 2.0 engine (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`, `DB_POOL_RECYCLE_SECONDS`), server-enforced PostgreSQL `statement_timeout`, and explicit `DB_SSL_MODE` validation (remote production defaults to `require` and rejects `disable`/`allow`/`prefer`).
  - PostgreSQL 16 schema across 19 tables (`organizations`, `users`, `user_sessions`, `workspaces`, `workspace_settings`, `organization_memberships`, `organization_invitations`, `pilot_invitations`, `workspace_memberships`, `auth_rate_limit_buckets`, `suppliers`, `documents`, `document_deletion_outbox`, `invoices`, `invoice_line_items`, `invoice_field_verifications`, `invoice_review_flags`, `review_actions`, `audit_events`) with `Numeric(14,2)` money precision, composite tenant foreign keys, `CHECK` constraints, and linear Alembic migrations (`0001` → `0005_pilot_invitations`).
- **Auth, Controlled Pilot Access Gate, Tenancy & Rate Limiting (`services/auth_service.py`, `services/pilot_invite_service.py`, `services/rate_limit_service.py`):**
  - Argon2id password hashing, `HttpOnly`/`SameSite=Lax` JWT access + rotating refresh-token family cookies, 4 workspace roles (`WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`), and PostgreSQL multi-worker buckets covering auth routes and per-user + per-(workspace, user) document upload/stream endpoints.
  - `REGISTRATION_MODE` (`auto` -> `invite_only` in `staging`/`production`, `open` in `development`/`test`) enforces single-use SHA-256 hashed email-bound `pilot_invitations` locked via `SELECT ... FOR UPDATE` and committed atomically with account/org/workspace provisioning. Existing `OrganizationInvitation` workflows remain intact.
- **Document Storage, Durable Deletion Outbox & Synchronous Malware Scanning (`services/storage_service.py`, `services/deletion_outbox_service.py`, `services/reconciliation_storage_service.py`, `services/scanner_service.py`, `maintenance.py`):**
  - Replaceable `DocumentStorage` interface (`LocalFilesystemStorage` + `S3DocumentStorage` private S3/MinIO with `AES256`/`aws:kms` SSE, bounded `<= 64 KB` streaming, magic-byte validation, zero public URLs, `CLEAN`-only streaming + `Content-Security-Policy: sandbox`).
  - Durable PostgreSQL `document_deletion_outbox` (`0004`) processed via `SELECT ... FOR UPDATE SKIP LOCKED` both one-shot and in the long-lived `python -m app.maintenance run-deletion-worker` service, plus safe `reconcile-storage` (`dry_run` default) and pilot-invite operator commands (`create-pilot-invite`, `list-pilot-invites`, `revoke-pilot-invite`).
- **Accounting, Reconciliation, Review & Reporting (`services/{supplier,reconciliation,invoice,review,report,audit}_service.py`):** Workspace-scoped Suppliers master, `Decimal` Indian GST reconciliation + advisory duplicate warnings, mandatory human `/verify`/`/flag`/`/flags/{id}/resolve`/`/reopen` workflows, SQL `Decimal` Reports + zero-filled monthly trends + formula-safe streaming CSV export, and append-only audit/review ledgers.

## 3. Container & Reverse-Proxy Architecture (`backend/Dockerfile`, `Dockerfile.frontend`, `deploy/nginx/`, `docker-compose.yml`)

- **Non-Root Containers:** Multi-stage `python:3.12-slim` image (`USER norus`) shared by FastAPI, Alembic `migrate`, and `worker`; multi-stage `node:22-alpine` -> `nginx:1.27-alpine` (`USER nginx`, port `8080`) serving the SPA bundle and proxying `/api/` with `X-Request-ID`, `16m` body cap, SPA `X-Frame-Options: DENY` + CSP `frame-ancestors 'none'`, and `/api/` `X-Frame-Options: SAMEORIGIN` so `DocumentPreview`'s same-origin `<iframe sandbox="allow-same-origin">` works alongside FastAPI `Content-Security-Policy: sandbox`.
- **TLS Termination Boundary:** Nginx runs plain HTTP on `:8080` inside the isolated network; external TLS 1.2+ termination and optional HSTS (`NGINX_HSTS_DIRECTIVE`) are required before staging/production internet exposure.

## 4. Remaining Deferred Scope (Post-Task 004)

- **Production Provisioning:** Cloud TLS 1.2+ ingress, managed secrets injection, automated PostgreSQL backups + tested PITR restore drills, log aggregation + alerting, email verification & password-reset flows, and Playwright browser E2E automation.
- **Post-MVP OCR & AI Extraction:** Asynchronous OCR and AI field-candidate extraction workers linked to bounding-box source evidence while keeping human verification strictly mandatory.

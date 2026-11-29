# ARCHITECTURE — NORUS BILLWISE

## 1. Frontend Architecture (`src/`)

The React 19 + TypeScript + Vite + Tailwind CSS v4 SPA follows a 4-layer client architecture wired to the Python FastAPI backend (with an explicit, default-off `VITE_DEMO_MODE` isolation path):

1. **Domain Layer (`src/types/domain.ts`)**: Strongly typed interfaces for `Invoice`, `InvoiceLineItem`, `InvoiceFieldMeta`, `Supplier`, `WorkspaceSettings`, and `ActivityEvent`.
2. **Services & API Layer (`src/services/`)**: Pure TypeScript modules decoupled from React UI:
   - `apiClient.ts` & `apiMappers.ts`: Cookie/CSRF (`norus_csrf_token` -> `X-CSRF-Token`) HTTP client with single-flight `401` refresh recovery, canonical DTO mapping, and a central `DEMO_MODE_API_BLOCKED` zero-`fetch` guard when `VITE_DEMO_MODE="true"`.
   - `demoDataService.ts`: Synthetic `.example` read-only workspace datasets for offline Demo Mode previews.
   - `formatters.ts`, `invoiceService.ts`, `reportService.ts`, `storageService.ts`: INR (`en-IN`) formatting, duplicate & GST reconciliation helpers, whitespace/control-char-aware CSV neutralization, and browser-local UI preference storage (`localUiPrefs` only).
3. **State Layer (`src/state/WorkspaceContext.tsx`)**: Centralized reactive workspace store managing auth session hydration, workspace switching with monotonic cancellation guards, and mandatory human-review (`requireHumanReview = true`) interactions.
4. **Presentation Layer (`src/components/` & `src/pages/`)**: `AuthScreen`, responsive navigation shell (`Sidebar`, `TopBar`, `AppShell`), `UploadInvoiceModal`, `FlagInvoiceModal`, `DocumentPreview` (`CLEAN`-only sandboxed streaming with blocked status notices), and 6 SPA routes (`Dashboard`, `Invoices`, `Review Centre`, `Suppliers`, `Reports`, `Settings`).

## 2. Implemented Backend Architecture (`backend/app/`, through Task 002.9 Batch 1)

- **API Server & Security Middleware (`main.py`, `core/`):** Python FastAPI modular monolith under `/api/v1` with pure ASGI `RequestIdMiddleware` and `DocumentUploadSizeLimitMiddleware` (`16 MiB` request body guard), trusted-proxy client IP validation, strict `Origin`/`Referer` + double-submit CSRF checks, and sanitized error envelopes (`500 INTERNAL_ERROR`).
- **Database & Migrations (`models/`, `alembic/`):** PostgreSQL 16 schema across 17 tables (`organizations`, `users`, `user_sessions`, `workspaces`, `workspace_settings`, `organization_memberships`, `organization_invitations`, `workspace_memberships`, `auth_rate_limit_buckets`, `suppliers`, `documents`, `invoices`, `invoice_line_items`, `invoice_field_verifications`, `invoice_review_flags`, `review_actions`, `audit_events`) with `Numeric(14,2)` money precision, composite tenant foreign keys, `CHECK` constraints, and linear Alembic migrations (`0001` -> `0003`).
- **Auth, Tenancy & Rate Limiting (`services/rate_limit_service.py`):** Argon2id password hashing, `HttpOnly`/`SameSite=Lax` JWT access + rotating refresh-token family cookies, 4 workspace roles (`WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`), and PostgreSQL multi-worker buckets covering auth routes and per-user + per-(workspace, user) document upload/stream endpoints (`429 RATE_LIMITED` + `Retry-After`, fail-closed on DB errors).
- **Document Storage & Synchronous Malware Scanning (`services/storage_service.py`, `services/scanner_service.py`, `services/document_service.py`):**
  - Replaceable `DocumentStorage` interface (currently `LocalFilesystemStorage` with canonical path/symlink containment, `15 MB` limit, magic-byte validation, and `CLEAN`-only streaming + `Content-Security-Policy: sandbox` on inline PDFs).
  - Replaceable `DocumentScanner` interface with synchronous `ClamAVDocumentScanner` (`zINSTREAM` over TCP or Unix socket, bounded wall-clock timeout, strict response parsing) enforcing fail-closed `PENDING -> CLEAN | INFECTED | FAILED` transitions, immediate `INFECTED` binary deletion (`403 DOCUMENT_INFECTED`), `FAILED` content blocking (`409 DOCUMENT_SCAN_NOT_CLEAN`), and `document.scanned` audit events. `staging`/`production` strictly require `DOCUMENT_SCANNER_MODE=clamav` against a live `clamd` daemon.
- **Accounting, Reconciliation, Review & Reporting (`services/{supplier,reconciliation,invoice,review,report,audit}_service.py`):** Workspace-scoped Suppliers master, `Decimal` Indian GST reconciliation + advisory duplicate warnings, mandatory human `/verify`/`/flag`/`/flags/{id}/resolve`/`/reopen` workflows, SQL `Decimal` Reports + zero-filled monthly trends + formula-safe streaming CSV export, and append-only audit/review ledgers.

## 3. Deferred & Planned Architecture (Task 002.9 Batches 2–3 & Task 003+)

- **Batch 2 (Object Storage & Hygiene):** `S3`/`MinIO` `DocumentStorage` adapter alongside `LocalFilesystemStorage`, plus safe orphan-blob cleanup for failed/abandoned uploads.
- **Batch 3 (Controlled Pilot Hardening):** Pilot Docker Compose + HTTPS reverse-proxy deployment configuration (`clamd` container, persistent storage, `COOKIE_SECURE=true`), retirement of temporary `VITE_DEMO_MODE`, DBA `SELECT`/`INSERT`-only role guidance for append-only audit tables, and live Playwright E2E verification.
- **Task 003+ (Post-MVP OCR & AI Extraction):** Asynchronous OCR and AI field-candidate extraction workers linked to document page/bounding-box source evidence while keeping human verification strictly mandatory.

# STATUS — Project Progress

**Current Milestone:** Task 002.9.2 — Fix CI #36 / #37 Backend Test Assertions (on top of `main` `230c1f0de8476ccbb472f7f76c2fede679ebbf69`)
**Status:** Commit `230c1f0` (**CI #37**, run `46596409755`) passed frontend checks and PostgreSQL 16 migrations, but failed Step 9 `pytest` due to two test-only defects in the `230c1f0` test additions (`Z` vs `+00:00` string equality in `test_deletion_backoff_and_dto_never_exposes_storage_key`, and an unallowed `"workspaceName"` field triggering `422` on `RegisterRequest(extra="forbid")` in `test_auth_rate_limit_bucket_isolation_and_real_429_enforcement`). Both are fixed locally in `backend/tests/test_storage_lifecycle.py`, awaiting GitHub publish + CI re-run. Batch 3 remains paused until backend CI is green.

---

## Completed Work in Task 002.9 — Batch 2 (Document Storage Abstraction, Deletion Outbox & Orphan Reconciliation)

1. **Pluggable Private Document Storage Abstraction (`backend/app/services/storage_service.py`, `backend/app/core/config.py`, `backend/app/api/v1/documents.py`, `backend/.env.example`)**
   - Extended `DocumentStorage` (`save_stream`, `open_stream`, `delete -> bool`, `exists`, `head_object`, `list_objects`) with `build_document_storage(settings)` wiring both `LocalFilesystemStorage` and new `S3DocumentStorage` (`boto3==1.35.99`).
   - Enforced private object storage (no public ACLs or presigned URLs), optional `AES256` or `aws:kms` server-side encryption, `SpooledTemporaryFile` bounded-RAM (`<= 64 KB` chunks) streaming + SHA-256 verification, magic-byte pre-validation before object writes, traversal/prefix isolation, explicit `StorageUnavailableError` (`503 STORAGE_UNAVAILABLE`) on I/O failures instead of silent error swallowing, and strict startup config validation.
   - **Operational Requirement:** Setting `DOCUMENT_STORAGE_BACKEND=s3` requires a private S3/MinIO bucket (`S3_BUCKET`, `S3_REGION`, optional `S3_ENDPOINT_URL`/`S3_USE_PATH_STYLE`, and either paired `S3_ACCESS_KEY_ID`/`S3_SECRET_ACCESS_KEY` or IAM role credentials).
2. **Durable Database Deletion Outbox (`backend/app/models/accounting.py`, `backend/alembic/versions/0004_doc_deletion_outbox.py`, `backend/app/services/deletion_outbox_service.py`, `backend/app/services/document_service.py`, `backend/app/schemas/documents.py`)**
   - Added `document_deletion_outbox` (`0004_doc_deletion_outbox`, atomic partial unique index on active keys) and integrated outbox enqueueing into `upload_workspace_document` whenever immediate `INFECTED` purge or DB-rollback cleanup fails.
   - Implemented PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` lease claiming (`process_deletion_batch`), bounded exponential retry backoff, dead-letter `FAILED` terminal tracking (never marking failed deletes `SUCCEEDED`), sanitized `WORKSPACE_ADMIN`-only `GET /api/v1/workspaces/{workspaceId}/documents/deletion-outbox` (omitting `storageKey`), and redacted logging.
3. **Safe Storage Orphan Reconciliation & Maintenance CLI (`backend/app/services/reconciliation_storage_service.py`, `backend/app/maintenance.py`)**
   - Implemented `reconcile_document_storage` defaulting strictly to `dry_run` (requiring explicit `cleanup` opt-in), skipping `.upload_*.part` temp files, enforcing configurable `min_age_seconds` grace periods, protecting `PENDING` scans and active/failed outbox jobs, supporting tenant/workspace prefix boundaries, reporting Category B missing objects (excluding purged `INFECTED` rows) without auto-deleting DB records, and aborting fail-closed (`ReconciliationAbortedError`) if DB or storage checks fail.
   - Added `python -m app.maintenance` (`process-deletions`, `reconcile-storage`, `deletion-status`) producing sanitized JSON summaries without raw `storageKey`s or credentials.
4. **Migration Parity & Automated Lifecycle Tests (`backend/tests/{test_config,test_models,test_migrations,test_storage_lifecycle}.py`)**
   - Updated model/migration assertions for 18 tables and head `0004_doc_deletion_outbox`, expanded `test_config.py`, and added offline + PostgreSQL 16 integration tests covering mocked `S3DocumentStorage`, `LocalFilesystemStorage` error propagation, deletion outbox retries/dead-lettering, concurrent worker locking + lease reclaim, orphan reconciliation protections + DB-error abort, and maintenance CLI output.
5. **Task 002.9.2 — CI #36 Test Stabilization (`backend/tests/test_storage_lifecycle.py`)**
   - Updated `test_deletion_backoff_and_dto_never_exposes_storage_key` to validate JSON serialization via Pydantic JSON mode (`model_dump(mode="json", by_alias=True)` / `model_dump_json(by_alias=True)`) and FastAPI `jsonable_encoder(...)`, keeping native `UUID`/`datetime` schema typing intact and verifying live `/deletion-outbox` UUID string serialization.
   - Added `reset_rate_limit_buckets` setup/teardown isolation across `test_storage_lifecycle.py` PostgreSQL HTTP tests (`make_client` and `test_s3_adapter_end_to_end_upload_clean_stream_and_rollback_outbox`) without weakening PostgreSQL rate limiting, plus `test_auth_rate_limit_bucket_isolation_and_real_429_enforcement` verifying real `429 RATE_LIMITED` + `Retry-After` enforcement and clean boundary reset.

---

## Completed Work in Task 002.9.1 (Migration `0003` Downgrade Data Compatibility)

1. **Confirmed CI #32 Root Cause & Migration `0003` Fix (`backend/alembic/versions/0003_document_failed_scan_status.py`)**
   - CI #32 (`46298837768` on `c15f4b15da30e414ff5daafeea06c95a97624122`) passed 146 backend tests and failed 1 (`tests/test_migrations.py::test_alembic_upgrade_and_downgrade_on_postgresql`) because `documents` rows with `scan_status='FAILED'` persisted by earlier integration tests violated the restored `0002` `ck_documents_document_scan_status_valid` CHECK constraint during `0003` `downgrade()`.
   - Updated `0003_document_failed_scan_status.py` `downgrade()` to map `scan_status = 'FAILED'` rows to `'PENDING'` via static SQL before restoring the legacy `0002` CHECK constraint, preserving document rows, metadata, storage keys, and audit events while keeping `/content` streaming fail-closed (`409 DOCUMENT_SCAN_NOT_CLEAN`, since only `'CLEAN'` is deliverable under both `0002` and `0003`).
2. **Migration & Content-Access Regression Coverage (`backend/tests/test_migrations.py`, `backend/tests/test_documents.py`)**
   - Added `test_alembic_0003_downgrade_to_0002_migrates_failed_documents_safely` testing a populated DB (`FAILED` + `CLEAN` documents and `audit_events`) across `upgrade("head") -> downgrade("0002_invites_and_rate_limits") -> legacy CHECK rejection of 'FAILED' -> upgrade("head")`, and fixed SQLAlchemy 2.0 `conn.begin()` ordering inside the two inspection blocks after CI #34 (`46357696572`).
   - Added offline unit test `test_get_clean_document_stream_fails_closed_for_non_clean_statuses` verifying `PENDING`, `SKIPPED_DEV`, `FAILED`, and `INFECTED` never stream or touch `storage.open_stream`.

---

## Completed Work in Task 002.9 — Batch 1 (Malware Scanning Pipeline + Document Rate Limiting)

1. **Replaceable Malware Scanner Port & Synchronous ClamAV `zINSTREAM` Adapter (`backend/app/services/scanner_service.py`, `backend/app/core/config.py`, `backend/.env.example`)**
   - Defined `DocumentScanner` protocol, `DocumentScanResult` (`verdict`, `scanner_engine`, `outcome_category`), strict stdlib-socket `ClamAVDocumentScanner` (`zINSTREAM` framing over TCP or Unix domain sockets with wall-clock deadline timeout and bounded response parsing), and `DevStubCleanScanner` (`development`/`test` only).
   - Added `DOCUMENT_SCANNER_MODE` (`clamav` default; `dev_stub_clean` / `disabled` rejected in `staging` and `production`), `CLAMAV_HOST`, `CLAMAV_PORT`, `CLAMAV_SOCKET_PATH`, `CLAMAV_TIMEOUT_SECONDS`, and document rate-limit settings with startup validation and `.env.example` documentation.
   - **Operational Requirement:** Deployments with `DOCUMENT_SCANNER_MODE="clamav"` (mandatory in `staging`/`production`) require a reachable `clamd` daemon via TCP (`CLAMAV_HOST`/`CLAMAV_PORT`) or Unix socket (`CLAMAV_SOCKET_PATH`); unreachable or timed-out `clamd` connections fail closed to `FAILED` without creating draft invoices or allowing content downloads.
2. **Fail-Closed Scan Lifecycle & Audit Trail (`backend/app/services/document_service.py`, `backend/app/api/v1/documents.py`)**
   - Integrated synchronous `PENDING -> CLEAN | INFECTED | FAILED` transitions in `upload_workspace_document` via `get_document_scanner`.
   - On `INFECTED`: deletes the uploaded binary immediately while preserving the `Document` row (`scan_status='INFECTED'`), omits draft invoice creation, emits `document.uploaded` + `document.scanned` (`blobDeleted: true`, no virus signature/path/host leakage), and blocks `/content` (`403 DOCUMENT_INFECTED`).
   - On `FAILED` (timeout, connection error, malformed output, or scanner exception): persists `scan_status='FAILED'` (never falls back to `CLEAN`), omits draft invoice creation, emits `document.scanned`, and blocks `/content` (`409 DOCUMENT_SCAN_NOT_CLEAN`).
3. **Document Upload & Content-Stream Rate Limiting (`backend/app/services/rate_limit_service.py`, `backend/app/api/v1/documents.py`)**
   - Extended PostgreSQL multi-worker `auth_rate_limit_buckets` with `enforce_document_rate_limit` for `POST /documents` (`upload`) and `GET /documents/{documentId}/content` (`stream`) using both user-wide (`doc_{action}:user:...`) and workspace+user (`doc_{action}:ws_user:...`) buckets so workspace switching cannot bypass limits.
   - Enforced `enforce_document_rate_limit` after authentication, CSRF, and workspace RBAC checks (`401`/`403`/`404` preserved without consuming quota), returning `HTTP 429 RATE_LIMITED` + `Retry-After` on limit breach and failing closed (`500 INTERNAL_ERROR`) on DB error.
4. **Minimal Frontend Compatibility & Unit/Integration Tests (`src/components/invoices/DocumentPreview.tsx`, `src/components/invoices/UploadInvoiceModal.tsx`, `src/state/WorkspaceContext.tsx`, `backend/tests/test_documents.py`, `backend/tests/test_config.py`)**
   - Updated `DocumentPreview.tsx` and `UploadInvoiceModal.tsx` to surface distinct `PENDING`, `INFECTED`, `FAILED`, and `SKIPPED_DEV` states cleanly without altering existing UI flows.
   - Added config validation tests, `ClamAVDocumentScanner` mock-socket wire/timeout/malformed-response unit tests, full PostgreSQL upload scan & audit tests, and upload/stream rate-limit integration tests.
   - **Batch 1.1 (`c15f4b15da30e414ff5daafeea06c95a97624122`):** Migrated `backend/tests/test_documents.py` from `dataclasses.replace(...)` on Pydantic v2 `Settings` to `.model_copy(update={...})`, hardened audit event assertions by event type, and sharpened host/port/exception leakage checks.

---

## Completed Work in Task 002.7.1 – 002.7.3 (Backend CI Stabilization — Merged on `main` `15ec27dc80156039f357bf11726a0a75c172394f`)

1. **Confirmed Root Cause & Fix (`backend/tests/test_reports_and_audit.py:519`)**
   - Aligned `Reviewer Note` CSV assertion with `InvoiceCreateRequest` `_clean_optional_note` `.strip()` persistence behavior (`"'@SUM(A1:A9) check\tnote"`), resolving the CI #27/#28 failure and passing GitHub Actions CI #30 (`45695099597`: `130 passed, 0 failed`).

---

## Completed Work in Task 002.8 & Task 002.8.2 (Temporary No-Login Demo Mode + Hardening)

1. **Explicit Reversible Configuration & Vite Hardening (`/.env.example`, `/src/config/demoMode.ts`, `/vite.config.ts`)**
   - Added `VITE_DEMO_MODE="false"` default in `.env.example` and a strict `resolveDemoMode` helper returning `false` unless explicitly set to `'true'` (no URL query parameter, `localStorage`, or network-error fallback).
   - **Task 002.8.2:** Hardened `vite.config.ts` (`checkProductionDemoModeWarning`) to inspect effective Vite configuration via `loadEnv(mode, process.cwd(), 'VITE_')` merged with `process.env`, ensuring `VITE_DEMO_MODE="true"` triggers the production security warning whether configured in `.env`, `.env.local`, `.env.production`, or shell environment, without exposing env vars via `define` or altering runtime defaults.
2. **Strict Frontend Network & Mutation Isolation (`/src/services/apiClient.ts`, `/src/services/demoDataService.ts`, `/src/state/WorkspaceContext.tsx`)**
   - Added a central `demoModeChecker` guard inside `ApiClient.requestRaw` and `tryRefreshSession` rejecting any attempted HTTP call with `ApiClientError(code: 'DEMO_MODE_API_BLOCKED')` before touching `fetch`, leaving all `backend/` auth/CSRF/RBAC/routes completely unchanged.
   - Built `demoDataService.ts` reusing `src/data/mockData.ts`, `invoiceService.ts`, and `reportService.ts` to hydrate read-only synthetic `.example` workspace data across Dashboard, Invoices, Review Centre, Suppliers, Reports (`6m`/`12m`/`all`, exceptions, audit events), and Settings.
   - Guarded `WorkspaceContext` hydration and all mutation/export methods so Demo Mode skips `/auth/me`, disables all backend mutations, keeps `localUiPrefs` strictly browser-local, and works cleanly on mobile and desktop.
3. **Demo Banner, Disabled Mutation Controls & Mobile Layout (`/src/App.tsx`, `/src/components/layout/{AppShell,TopBar}.tsx`, `/src/components/invoices/DocumentPreview.tsx`, 6 SPA Pages)**
   - Added a high-visibility responsive **`DEMO MODE — SAMPLE DATA`** banner in `AppShell`, disabled Sign Out in `TopBar`, suppressed remote document content/download URLs in `DocumentPreview` (`resolveDocumentPreviewUrls`), disabled uploads/manual creation/editing/verification/flagging/flag resolution/reopening/deletion/supplier management/settings saves/CSV export with clear notices, and refined `ReportsPage` / `CardHeader` mobile wrapping.
4. **Expanded Regression Suite (`/tests/demoMode.test.ts` — 25 total tests across `tests/*.test.ts`)**
   - Covers `resolveDemoMode` strict defaults, direct Dashboard bypass vs. `AuthScreen` normal flow (`getInitialWorkspaceAuthState`, `resolveAppViewState`), Demo banner conditional visibility (`shouldShowDemoBanner`), zero-`fetch` `ApiClient` blocking across all 26 endpoints (`DEMO_MODE_API_BLOCKED`), `DocumentPreview` remote URL suppression even when `CLEAN`, mutation throwing + `localUiPrefs` storage isolation, all 6 synthetic workspace datasets, `vite.config.ts` `loadEnv` production warning across `.env.local`/`.env.production`/`process.env`, and all Task 002.7 (`tests/apiClient.test.ts`) and core (`tests/services.test.ts`) suites.

---

## Completed Work in Task 002.7 (Merged on `main` `2fdde31f67ef8ec541d666fe21525f7978dd2795`)

1. **Backend Reports, Formula-Safe CSV Export & Audit Validation (`backend/app/schemas/reports.py`, `backend/app/services/report_service.py`, `backend/app/api/v1/reports.py`, `backend/app/api/v1/__init__.py`, `backend/app/services/audit_service.py`)**
   - Mounted `/api/v1/workspaces/{workspaceId}/reports/summary`, `/monthly-trend`, `/exceptions`, and `/export.csv`.
   - Implemented single-query SQL `Decimal` summary aggregations (plus separate `OPEN` flag count query to avoid join fan-out double counting), mixed-currency `409 MIXED_CURRENCY_NOT_SUPPORTED` guards, `isStatutoryFilingReport = false` operational disclaimer, PostgreSQL `DATE_TRUNC('month', invoice_date)` chronological zero-filled trends (`excludedCount`, `outOfWindowCount`), and a paginated exceptions feed with batched `OPEN` flags and latest `ReviewAction` snippets (zero N+1).
   - Implemented streaming RFC-4180 CSV export (`yield_per(500)`) with whitespace/control-char-aware formula-injection neutralization (preserving signed negative `Decimal` totals), `MAX_CSV_EXPORT_ROWS = 10_000` (`422 EXPORT_ROW_LIMIT_EXCEEDED`), `Due Date` / `Verified At` / `Verified By` columns, `UPLOADER` `403` restriction, and `report.csv_exported` audit logging.
   - Added `dateFrom <= dateTo` validation (`422`) and deterministic `(created_at DESC, id DESC)` tie-breaking to `audit_service.list_workspace_audit_events`.
2. **Frontend API Client, Auth Gate & Full Workspace Integration (`src/`, `vite.config.ts`, `.env.example`)**
   - Configured Vite `/api` dev proxy (`VITE_API_PROXY_TARGET`, `VITE_API_BASE_URL`) and added `src/services/apiClient.ts` (`credentials: 'include'`, `norus_csrf_token` -> `X-CSRF-Token`, single-flight `401` `/auth/refresh` recovery, typed `ApiClientError`) plus `src/services/apiMappers.ts` aligned to backend canonical `fieldKey`s and `UPLOADER` restrictions.
   - Rebuilt `src/state/WorkspaceContext.tsx` and added `src/components/auth/AuthScreen.tsx` to hydrate real cookie sessions (`/auth/me`), switch workspaces safely with monotonic request sequence + `AbortController` cancellation guards, enforce `requireHumanReview = true`, and isolate `localStorage` strictly to browser UI density preferences (`compactTables`).
   - Wired `Sidebar`, `TopBar`, `UploadInvoiceModal` (`<= 15 MB` multipart upload), `FlagInvoiceModal`, `DocumentPreview` (`CLEAN`-only sandboxed preview with scan-status warning notice), and all 6 SPA pages (`DashboardPage`, `InvoicesPage`, `ReviewCentrePage`, `SuppliersPage`, `ReportsPage`, `SettingsPage`) to live FastAPI endpoints with explicit loading, error, empty, RBAC, variance acknowledgment, flag resolution, reopen, and review-history dialogs.
   - Hardened `src/services/reportService.ts` CSV cell neutralization for leading whitespace/control characters and NUL bytes.
3. **Automated Tests (`backend/tests/test_reports_and_audit.py`, `backend/tests/test_review.py`, `tests/apiClient.test.ts`)**
   - Added offline unit + PostgreSQL 16 integration tests for Reports summary, monthly trends, mixed-currency `409`, exceptions pagination, CSV formula neutralization, row limits, `/audit-events` filters/`UPLOADER` scoping/tied timestamps/`405` immutability, plus the Task 002.6 `test_flagging_verified_invoice_clears_verifier_and_history_page2_tie_breaking` regression test.
   - Added 6 frontend test suites (`tests/apiClient.test.ts`) verifying URL/cookie helpers, error envelopes, CSRF + `credentials: 'include'` + single-flight refresh, single `unauthorizedHandler` invocation, `apiMappers`, whitespace-prefixed CSV neutralization, and request-sequence stale-response protection.

---

## Prior Completed Work on `main` (`7d4783dc` and earlier)

- **Task 002.6 (`bfa17947` → `7d4783dc`):** Human Review Workflow, Exception Flags & Immutable Audit Ledger (`/verify`, `/flag`, `/flags/{flagId}/resolve`, `/reopen`, `/review-history`); verified green on GitHub Actions CI #26 (`45016892293`).
- **Task 002.5A (`606ac011` → `bfa17947`):** Fixed `fieldKey` camelCase normalization and `DRAFT-<8hex>` placeholder duplicate matching (`CI #25` `45015052231` green).
- **Task 002.5 (`389868fa` → `606ac011`):** Dedicated `Decimal` Indian GST & line-item reconciliation engine, advisory duplicate detection, and workspace-scoped Invoices CRUD/search/filter/sort API.
- **Task 002.4H (`b3e04609` → `389868fa`):** Removed obsolete root patch `NORUS-TASK-002-4D.patch` and aligned milestone docs (`CI #23` `45011666003` green).
- **Task 002.4G (`b3e04609`):** Fixed case-sensitive regex assertion in `test_settings_rejects_blank_document_storage_root` (`CI #22` `45010488214` green).
- **Task 002.4D (`a793a7f9` → `f7cd90c4`):** `status.HTTP_413_REQUEST_ENTITY_TOO_LARGE` Starlette compatibility fix and `task-002-4c.patch` removal.
- **Task 002.4C (`1adcbdcd`):** Migration `0003_doc_failed_scan_status`, pure ASGI `RequestIdMiddleware` & `DocumentUploadSizeLimitMiddleware` (`16 MiB`), inline PDF `Content-Security-Policy: sandbox`, and pre-storage NUL validation.
- **Task 002.4B (`e255af40`):** Pluggable `DocumentStorage` + `LocalFilesystemStorage` (UUID keys, canonical path & symlink containment, `15 MB` cap, magic-byte validation, `CLEAN`-only streaming).
- **Task 002.4A (`c0c0b615` + `fa899175a`):** Suppliers Master API (`GET`/`POST`/`PATCH` `/suppliers`, GSTIN/PAN normalization, SQL aggregates, RBAC, CSRF, audit events).
- **Task 002.3 (`125857a` / `a873fcb`):** Auth/session/CSRF/RBAC foundation with Argon2id, `HttpOnly`/`SameSite=Lax` cookies, rotating refresh token families, PostgreSQL rate limiting, and anti-enumeration invitations.
- **Task 001 – 002.2B:** React 19 + TypeScript + Tailwind CSS v4 frontend SPA and FastAPI modular monolith foundation.

---

## Implemented vs. Deferred & MVP-Readiness Boundary

- **GitHub Actions Remote CI Status:**
  - **CI #30 (`45695099597`, `main` `15ec27dc80156039f357bf11726a0a75c172394f`):** Frontend Node 22 (`PASS`), Backend Python 3.12 + PostgreSQL 16 migrations & `pytest -v -ra` (`130 passed, 0 failed` — `PASS`).
  - **CI #31 (`46297195060`, `main` `084e93391394ed4277789c4173405b917b9c9051`):** Frontend (`PASS`), Backend PG16 `alembic upgrade head` (`PASS`), Backend Step 9 `pytest -v -ra` (`FAIL` — `dataclasses.replace` on Pydantic v2 `Settings`).
  - **CI #35 (`46359287912`, `main` `5b552bcaa87724cdbd0544cc39ff523ae84cd727`):** Frontend Node 22 (`PASS`), Backend Python 3.12 + PostgreSQL 16 migrations & `pytest -v -ra` (`PASS`).
  - **CI #36 (`46362763410`, `main` `9857c75`):** Frontend (`PASS`), Backend PG16 migrations (`PASS`), Backend `pytest` (`157 passed, 2 failed` — `test_deletion_backoff_and_dto_never_exposes_storage_key` UUID `json.dumps` `TypeError` and `test_s3_adapter_end_to_end_upload_clean_stream_and_rollback_outbox` `429 RATE_LIMITED` rate-limit bucket carryover).
  - **CI #37 (`46596409755`, `main` `230c1f0de8476ccbb472f7f76c2fede679ebbf69`):** Frontend (`PASS`), Backend PG16 migrations (`PASS`), Backend Step 9 `pytest` (`FAIL` — raw log download `HTTP 403`; static audit of `230c1f0` confirmed two test-only bugs in `test_storage_lifecycle.py`: Pydantic v2 `Z` vs `+00:00` equality and extra `"workspaceName"` `422` on `RegisterRequest`). Fixed locally in `backend/tests/test_storage_lifecycle.py`; awaiting GitHub publish + CI re-run.
- **Locally Executed & Passing (Container):** React TypeScript lint (`npm run lint`), 25 frontend unit tests (`npm test`), production bundle (`npm run build`), Python bytecode compilation (`python3 -m compileall -q backend/app backend/alembic backend/tests`), and stdlib TCP socket checks on `ClamAVDocumentScanner` (`python3`).
- **Locally Blocked:** Live `pytest` execution (`backend/tests/`), Alembic migrations against PostgreSQL 16, and live Playwright browser verification against a running FastAPI + PostgreSQL 16 + `clamd` stack remain `BLOCKED` inside this container due to absent Python 3.12, `pip`, `pytest`, backend Python dependencies (`boto3`, `fastapi`, `sqlalchemy`, `pydantic`), Chromium, `clamd`, and PostgreSQL 16.
- **Known Batch 1 / Batch 2 Operational Limitations:**
  - Scanning runs synchronously during HTTP upload (suitable for initial controlled-pilot throughput up to 15 MB per file, subject to `CLAMAV_TIMEOUT_SECONDS`); deployments with `DOCUMENT_SCANNER_MODE=clamav` require a live `clamd` daemon; `DOCUMENT_STORAGE_BACKEND=s3` requires a private bucket + IAM/key credentials; deletion outbox processing and orphan reconciliation run via `python -m app.maintenance`.
- **A. Required Immediately Next (Verify Task 002.9.2 in CI):**
  - Publish Task 002.9.2 changes to GitHub and confirm both `verify-frontend` and `verify-backend` pass end-to-end on GitHub Actions.
- **B. Remaining Task 002.9 Scope Before Controlled Accounting-Firm Pilot (Batches 2 & 3):**
  - **Batch 2:** Add `S3`/`MinIO` `DocumentStorage` adapter support alongside `LocalFilesystemStorage` + orphan-blob lifecycle cleanup.
  - **Batch 3:** Provide controlled pilot Docker Compose / HTTPS reverse-proxy deployment configuration (`COOKIE_SECURE=true`, `CORS_ORIGINS`, `TRUSTED_PROXIES`, `clamd` container, persistent storage), retire temporary `VITE_DEMO_MODE` bypass, verify DBA `SELECT`/`INSERT`-only role guidance on append-only audit tables, and run live Playwright Chromium E2E verification against FastAPI + PostgreSQL 16 + ClamAV.
- **C. Required Before General Production Deployment:**
  - Quarantine alerting, workspace storage quotas, automated PostgreSQL backups + PITR restore drills, email verification & password-reset flows, data retention/deletion workflows, and structured monitoring/alerting.
- **D. Later Releases (Post-MVP):**
  - Automated OCR/AI field extraction + bounding-box evidence workers, bulk CSV/ERP export adapters (Tally/Zoho/SAP), and multi-office practice analytics.

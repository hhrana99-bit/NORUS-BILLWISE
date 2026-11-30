# NEXT_TASK — Exact Next Recommended Development Task

## Baseline & Checkpoint (`c15f4b15da30e414ff5daafeea06c95a97624122` + Task 002.9.1 Workspace Fix)

- **CI #30 (`45695099597` on `15ec27dc80156039f357bf11726a0a75c172394f`):** `PASS` (Frontend Node 22 + Backend Python 3.12 / PostgreSQL 16 `130 passed, 0 failed`).
- **CI #31 (`46297195060` on `084e93391394ed4277789c4173405b917b9c9051`):** `FAIL` (Frontend `PASS`, Backend `alembic upgrade head` `PASS`, Step 9 `pytest -v -ra` `FAIL` due to `dataclasses.replace` on Pydantic v2 `Settings`).
- **CI #32 (`46298837768` on `c15f4b15da30e414ff5daafeea06c95a97624122`):** `FAIL` (`verify-frontend` `PASS`; `verify-backend` `146 passed, 1 failed` — `tests/test_migrations.py::test_alembic_upgrade_and_downgrade_on_postgresql` failed on `0003` `downgrade()` `IntegrityError` when `scan_status='FAILED'` rows already existed in `documents`).

**Task 002.9.1 Implemented Locally (Awaiting Remote CI / PostgreSQL 16 Verification):**
- Fixed `backend/alembic/versions/0003_document_failed_scan_status.py` `downgrade()` to map `FAILED -> PENDING` before restoring the legacy `0002` CHECK constraint (keeping document access fail-closed while preserving metadata and audit history) and added PostgreSQL data-migration + offline fail-closed stream regression tests in `backend/tests/test_migrations.py` and `backend/tests/test_documents.py`.
- **Immediate Verification Prerequisite:** Commit/push Task 002.9.1 to a branch/PR and run GitHub Actions CI (`verify-frontend` + `verify-backend` `pytest -v -ra` on Python 3.12 + PostgreSQL 16) to confirm all backend tests pass before starting Batch 2.

---

## Immediate Next Implementation Batch: NORUS BILLWISE TASK 002.9 — BATCH 2 (Production Object Storage & Orphan Cleanup)

### Objective
Enable durable, multi-instance object storage for pilot and production deployments alongside safe orphan-blob cleanup without breaking `LocalFilesystemStorage` for local development/tests.

### Deliverables (Remaining Task 002.9 Scope)

1. **Batch 2 — Production Object Storage (`S3` / `MinIO` Adapter) & Orphan Blob Cleanup**
   - Implement an `S3DocumentStorage` adapter alongside `LocalFilesystemStorage` behind the existing `DocumentStorage` interface (supporting SSE encryption options and bounded chunk streaming).
   - Implement safe orphan-blob cleanup mechanics for failed/abandoned uploads while strictly preserving `Document` metadata and audit trails.
2. **Batch 3 — Controlled Pilot Deployment Config, Demo Mode Retirement & Live Full-Stack E2E**
   - Provide pilot Docker Compose + HTTPS reverse-proxy deployment configuration (`COOKIE_SECURE=true`, `CORS_ORIGINS`, `TRUSTED_PROXIES`, `clamd`, persistent PostgreSQL/storage volumes) and `SELECT`/`INSERT`-only DBA role guidance on `review_actions` and `audit_events`.
   - Retire temporary `VITE_DEMO_MODE` login bypass before pilot customer access.
   - Run live Playwright Chromium E2E verification against FastAPI + PostgreSQL 16 + `clamd` across all 6 UI routes.

---

## Subsequent Releases (Toward General Availability & Post-MVP)

- **Auth & Compliance Polish:** Email verification (`users.email_verified_at`), password-reset token lifecycle, workspace storage quotas, automated PostgreSQL PITR restore drills, and structured metrics/alerting.
- **Task 003+ (OCR & AI Extraction):** Asynchronous OCR/AI extraction workers proposing invoice field candidates and bounding-box source evidence while keeping human verification (`requireHumanReview = true`) strictly mandatory.

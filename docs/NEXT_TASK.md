# NEXT_TASK — Exact Next Recommended Development Task

## Baseline & Checkpoint (`5b552bcaa87724cdbd0544cc39ff523ae84cd727` + Task 002.9 Batch 2)

- **CI #35 (`46359287912` on `5b552bcaa87724cdbd0544cc39ff523ae84cd727`):** `PASS` (`verify-frontend` Node 22 + `verify-backend` Python 3.12 / PostgreSQL 16 green).
- **Task 002.9 Batch 2 (Workspace Changes Ready for CI):** Added `S3DocumentStorage` alongside `LocalFilesystemStorage`, Alembic migration `0004_doc_deletion_outbox`, durable `document_deletion_outbox` worker processing (`FOR UPDATE SKIP LOCKED`), safe orphan reconciliation (`dry_run` default + explicit `cleanup`), `python -m app.maintenance` CLI, and comprehensive tests in `backend/tests/test_storage_lifecycle.py`.

**Immediate Verification Prerequisite:** Publish the Batch 2 changes on a branch and verify GitHub Actions CI (`verify-frontend` + `verify-backend` `pytest -v -ra` on Python 3.12 + PostgreSQL 16) passes before starting Batch 3.

---

## Immediate Next Implementation Batch: NORUS BILLWISE TASK 002.9 — BATCH 3 (Controlled Pilot Deployment, Demo Mode Retirement & Live E2E)

### Objective
Finalize controlled accounting-firm pilot readiness with reproducible container deployment, hardened production configuration, Demo Mode retirement, and live full-stack Playwright E2E verification.

### Deliverables (Remaining Task 002.9 Scope)

1. **Pilot Docker Compose & Reverse-Proxy Deployment Hardening**
   - Provide reproducible Docker Compose / reverse-proxy deployment templates (`COOKIE_SECURE=true`, explicit `CORS_ORIGINS`, `TRUSTED_PROXIES`, `clamd`, PostgreSQL 16, S3/MinIO or persistent volume, and scheduled/worker execution of `python -m app.maintenance process-deletions` + `reconcile-storage`).
   - Document and verify DBA `SELECT`/`INSERT`-only role guidance on append-only `review_actions` and `audit_events` tables.
2. **Retire Temporary Demo Mode Login Bypass**
   - Remove or lock down `VITE_DEMO_MODE` prior to live pilot customer onboarding.
3. **Live Full-Stack Playwright Chromium E2E Verification**
   - Execute full-stack Playwright Chromium checks against running FastAPI + PostgreSQL 16 + `clamd` + configured object storage across all 6 frontend routes.

---

## Subsequent Releases (Toward General Availability & Post-MVP)

- **Auth & Compliance Polish:** Email verification (`users.email_verified_at`), password-reset token lifecycle, workspace storage quotas, automated PostgreSQL PITR restore drills, and structured metrics/alerting.
- **Task 003+ (OCR & AI Extraction):** Asynchronous OCR/AI extraction workers proposing invoice field candidates and bounding-box source evidence while keeping human verification (`requireHumanReview = true`) strictly mandatory.

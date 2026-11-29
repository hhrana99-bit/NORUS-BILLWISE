# NEXT_TASK — Exact Next Recommended Development Task

## Baseline & Checkpoint (`c15f4b15da30e414ff5daafeea06c95a97624122` — Task 002.9 Batch 1 + Batch 1.1 on `main`)

- **CI #30 (`45695099597` on `15ec27dc80156039f357bf11726a0a75c172394f`):** `PASS` (Frontend Node 22 + Backend Python 3.12 / PostgreSQL 16 `130 passed, 0 failed`).
- **CI #31 (`46297195060` on `084e93391394ed4277789c4173405b917b9c9051`):** `FAIL` (Frontend `PASS`, Backend `alembic upgrade head` `PASS`, Step 9 `pytest -v -ra` `FAIL` due to `dataclasses.replace` on Pydantic v2 `Settings`).
- **CI #32 (`46298837768` on `c15f4b15da30e414ff5daafeea06c95a97624122`):** `FAIL` — `verify-frontend` (`job=141458856773`) `PASS`; `verify-backend` (`job=141458857060`) passed Python compilation, `Settings`/`NoDecode` initialization, and PG16 `alembic upgrade head`, **but Step 9 (`pytest -v -ra`) exited 1 in 36s**. Raw job logs require authenticated GitHub access (`HTTP 403` anonymously).

**Task 002.9 Batch 1 Implemented (Blocked Pending CI #32 `pytest` Failure Diagnosis & Repair):**
- Synchronous `DocumentScanner` protocol + `ClamAVDocumentScanner` (`zINSTREAM` TCP/Unix sockets, bounded timeouts, fail-closed `PENDING -> CLEAN | INFECTED | FAILED` transitions), `INFECTED` binary deletion preserving `Document` + `document.scanned` audit trail, strict staging/production `clamav` mode enforcement, PostgreSQL upload/content-stream rate limits (`429 RATE_LIMITED` + `Retry-After`), and minimal frontend `DocumentPreview`/`UploadInvoiceModal` status compatibility.
- **Immediate Blocker Before Batch 2:** Inspect authenticated CI #32 (`46298837768`, job `141458857060`) Step 9 `pytest -v -ra` failure output (or reproduce under Python 3.12 + PostgreSQL 16), repair any confirmed defect, and verify `verify-frontend` + `verify-backend` pass cleanly in GitHub Actions.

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

# NEXT_TASK — Exact Next Recommended Development Task

## Baseline & Checkpoint (`e8a95a49` CI #41 FAILED → Task 004.7A & 004.7B Local Repair Complete)

- **CI #38 (`05ef8b257c56422dd3df16e5ed98e950ce781587`):** `PASS` (`verify-frontend` + `verify-backend` green).
- **CI #39 / #40 (`87e632a9`, `82c6a7b8`):** `verify-frontend` `PASS`, `verify-backend` `FAIL` in Step 9 (`pytest -v -ra`) due to `StreamHandler(sys.stdout)` contaminating CLI JSON `stdout`, plus `.gitignore` excluding `deploy/.env.compose.example`.
- **CI #41 (`e8a95a4944261e7035dc4b79d963cf5d20e4c5f0`):** `verify-frontend` `PASS`; `verify-backend` `177 passed, 3 failed` due to `backend/alembic/env.py` calling `fileConfig(..., disable_existing_loggers=True)` during `test_migrations.py`, plus `deploy/.env.compose.example` remaining absent on remote `main`.
- **Task 004.7A + Task 004.7B (Completed in Workspace, Awaiting Approval & GitHub CI Verification):**
  - **Task 004.7A:** Guarded `fileConfig(..., disable_existing_loggers=False)` in `backend/alembic/env.py`, added `_reenable_application_loggers()` in `backend/app/core/logging.py`, added `_isolate_root_logging_state` autouse fixture in `backend/tests/conftest.py`, and added regression tests in `backend/tests/test_logging.py`.
  - **Task 004.7B:** Fixed `deploy/integration/verify_stack.py` CSV export route to `/api/v1/workspaces/{workspace_id}/reports/export.csv` with unauthenticated `401`, foreign-workspace `404`, and CSV security header assertions; verified `deploy/.env.compose.example` placeholders and `.gitignore` tracking exceptions; completed Docker Compose safety review (noting local HTTP-only boundary, `TRUSTED_PROXIES` RFC1918 scope, and `change-me` hyphen vs `CHANGE_ME` underscore config check).

---

## Immediate Verification Before Pilot Go-Live

1. **Publish Task 004.7A + 004.7B Repair & Verify GitHub Actions CI Passes:** Upon explicit approval, synchronize the updated workspace (including `deploy/.env.compose.example`) and confirm both `verify-frontend` (including Vite demo build blocker test) and `verify-backend` (`0005_pilot_invitations`, `test_logging.py`, `test_pilot_registration.py`, `test_storage_lifecycle.py`, `test_health_and_app.py`, `test_config.py`, all 182+ tests) pass cleanly on GitHub Actions.
2. **Execute Live Compose Integration Suite on a Docker Host:** Run `bash deploy/integration/run-compose-e2e.sh` against real `postgres:16`, `clamd`, and `minio` containers and confirm zero errors using synthetic files only.

---

## Next Implementation Task (Task 005 — Pilot Operational Hardening & Backup/TLS Readiness)

1. **Cloud TLS Ingress, Secrets & Managed Database Provisioning:** Provision HTTPS TLS 1.2+ termination in front of Nginx (`COOKIE_SECURE=true`, `HSTS`, `DB_SSL_MODE=require|verify-full`, KMS/SSE-S3 encryption, and secret manager injection — never `.env` files in production hosts).
2. **PostgreSQL Automated Backups, PITR Restore Drill & Monitoring:** Configure automated daily snapshots + WAL archiving, document and execute a tested restore drill, and wire external log/readiness alerting + quarantined/failed-scan notifications.
3. **Auth Recovery & Workspace Quotas:** Implement email verification (`users.email_verified_at`), password-reset token lifecycle, workspace storage quotas, and DBA `SELECT`/`INSERT`-only role guidance on `review_actions` and `audit_events`.
4. **Post-Pilot (OCR & Candidate Extraction):** Add asynchronous OCR/AI field-candidate extraction workers linked to document page/bounding-box source evidence while keeping mandatory human sign-off (`requireHumanReview = true`) strictly enforced.

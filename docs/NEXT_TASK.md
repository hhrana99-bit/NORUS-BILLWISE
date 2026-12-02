# NEXT_TASK — Exact Next Recommended Development Task

## Baseline & Checkpoint (`82c6a7b8` CI #40 FAILED → Task 004.4 Local Repair Complete)

- **CI #38 (`05ef8b257c56422dd3df16e5ed98e950ce781587`):** `PASS` (`verify-frontend` + `verify-backend` green).
- **CI #39 / #40 (`87e632a9`, `82c6a7b8`):** `verify-frontend` `PASS`, `verify-backend` `FAIL` in Step 9 (`pytest -v -ra`) due to `StreamHandler(sys.stdout)` contaminating CLI JSON `stdout`, plus `.gitignore` excluding `deploy/.env.compose.example`.
- **Task 004 + Task 004.2 + Task 004.4 (Completed in Workspace, Awaiting Approval & GitHub CI Verification):**
  - Fixed operational logging in `backend/app/core/logging.py` to target `sys.stderr` with single `_norus_managed` handler deduplication so CLI JSON remains exclusively on `sys.stdout`.
  - Added narrow `.gitignore` exceptions (`!.env.example`, `!backend/.env.example`, `!deploy/.env.compose.example`) while keeping real `.env` files ignored.
  - Added `stdout`/`stderr`, duplicate-handler, storage/deletion CLI, and subprocess JSON regression tests in `test_logging.py` and `test_pilot_registration.py`.
  - Preserved all Task 004 container/proxy/pilot-gate/readiness/DB hardening and Task 002.9 Batch 2 storage lifecycle behavior.

---

## Immediate Verification Before Pilot Go-Live

1. **Publish Task 004.4 Repair & Verify GitHub Actions CI Passes:** Upon explicit approval, synchronize the updated workspace and confirm both `verify-frontend` (including Vite demo build blocker test) and `verify-backend` (`0005_pilot_invitations`, `test_logging.py`, `test_pilot_registration.py`, `test_storage_lifecycle.py`, `test_health_and_app.py`, `test_config.py`) pass cleanly on GitHub Actions.
2. **Execute Live Compose Integration Suite on a Docker Host:** Run `bash deploy/integration/run-compose-e2e.sh` against real `postgres:16`, `clamd`, and `minio` containers and confirm zero errors using synthetic files only.

---

## Next Implementation Task (Task 005 — Pilot Operational Hardening & Backup/TLS Readiness)

1. **Cloud TLS Ingress, Secrets & Managed Database Provisioning:** Provision HTTPS TLS 1.2+ termination in front of Nginx (`COOKIE_SECURE=true`, `HSTS`, `DB_SSL_MODE=require|verify-full`, KMS/SSE-S3 encryption, and secret manager injection — never `.env` files in production hosts).
2. **PostgreSQL Automated Backups, PITR Restore Drill & Monitoring:** Configure automated daily snapshots + WAL archiving, document and execute a tested restore drill, and wire external log/readiness alerting + quarantined/failed-scan notifications.
3. **Auth Recovery & Workspace Quotas:** Implement email verification (`users.email_verified_at`), password-reset token lifecycle, workspace storage quotas, and DBA `SELECT`/`INSERT`-only role guidance on `review_actions` and `audit_events`.
4. **Post-Pilot (OCR & Candidate Extraction):** Add asynchronous OCR/AI field-candidate extraction workers linked to document page/bounding-box source evidence while keeping mandatory human sign-off (`requireHumanReview = true`) strictly enforced.

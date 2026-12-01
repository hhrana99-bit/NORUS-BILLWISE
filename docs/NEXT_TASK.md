# NEXT_TASK — Exact Next Recommended Development Task

## Baseline & Checkpoint (`05ef8b257c56422dd3df16e5ed98e950ce781587` + Task 004 Workspace Changes)

- **CI #38 (`05ef8b257c56422dd3df16e5ed98e950ce781587`):** `PASS` (`verify-frontend` + `verify-backend` green).
- **Task 004 (Completed Locally, Awaiting Review & CI / Live Docker Host Run):**
  - Containerized backend (`backend/Dockerfile`) & Nginx SPA proxy (`Dockerfile.frontend`, `deploy/nginx/*`, TLS boundary docs), plus isolated staging/local `docker-compose.yml` (`postgres:16`, `clamav`, private `minio`, `migrate`, `backend`, `worker`, `frontend`).
  - Hardened DB engine pooling, statement timeout, `DB_SSL_MODE` validation, fatal production `VITE_DEMO_MODE=true` build blocker, invite-only `pilot_invitations` (`0005`) + CLI, structured redacted JSON logging (`requestId` correlation), `/api/v1/ready` DB/ClamAV/storage checks, honest copy cleanup, and repeatable `deploy/integration/verify_stack.py` E2E script.

---

## Immediate Verification Before Pilot Go-Live

1. **Publish Task 004 Changes on a Branch & Verify GitHub Actions CI:** Confirm both `verify-frontend` (including Vite demo build blocker test) and `verify-backend` (`0005_pilot_invitations`, `test_logging.py`, `test_pilot_registration.py`, `test_health_and_app.py`, `test_config.py`) pass on `main` / PR.
2. **Execute Live Compose Integration Suite on a Docker Host:** Run `bash deploy/integration/run-compose-e2e.sh` against real `postgres:16`, `clamd`, and `minio` containers and confirm zero errors using synthetic files only.

---

## Next Implementation Task (Task 005 — Pilot Operational Hardening & Backup/TLS Readiness)

1. **Cloud TLS Ingress, Secrets & Managed Database Provisioning:** Provision HTTPS TLS 1.2+ termination in front of Nginx (`COOKIE_SECURE=true`, `HSTS`, `DB_SSL_MODE=require|verify-full`, KMS/SSE-S3 encryption, and secret manager injection — never `.env` files in production hosts).
2. **PostgreSQL Automated Backups, PITR Restore Drill & Monitoring:** Configure automated daily snapshots + WAL archiving, document and execute a tested restore drill, and wire external log/readiness alerting + quarantined/failed-scan notifications.
3. **Auth Recovery & Workspace Quotas:** Implement email verification (`users.email_verified_at`), password-reset token lifecycle, workspace storage quotas, and DBA `SELECT`/`INSERT`-only role guidance on `review_actions` and `audit_events`.
4. **Post-Pilot (OCR & Candidate Extraction):** Add asynchronous OCR/AI field-candidate extraction workers linked to document page/bounding-box source evidence while keeping mandatory human sign-off (`requireHumanReview = true`) strictly enforced.

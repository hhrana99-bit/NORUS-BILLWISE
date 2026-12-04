# NEXT_TASK — Post-Release-Candidate Verification & Production Provisioning (Track 005)

## Immediate Publication & Verification Actions (Before Pilot Onboarding)

1. **Synchronize Workspace & Include `deploy/.env.compose.example`:**
   - Synchronize workspace changes to `https://github.com/hhrana99-bit/NORUS-BILLWISE` (`main`).
   - Verify `git ls-files deploy/.env.compose.example deploy/env.staging.example deploy/env.production.example` shows all three templates tracked on `main` (if AI Studio sync skips dotfile `deploy/.env.compose.example`, add it explicitly with `git add deploy/.env.compose.example` from a local clone).
2. **Confirm GitHub Actions CI Green on Release Candidate Commit:**
   - Verify both `verify-frontend` (`npm run lint`, `npm test` 27/27, `npm run build`, `VITE_DEMO_MODE=true` hard fail) and `verify-backend` (`alembic upgrade head`, `pytest -v -ra` including `test_config.py`, `test_change_password_*`, and `test_change_password_rate_limit_*` tests) pass on `main`.
3. **Execute Live Docker Compose Integration Suite (`deploy/integration/run-compose-e2e.sh`):**
   - Run on a Linux/macOS host with Docker + Compose against live `postgres:16`, `clamd`, and `minio` using synthetic files only, confirming `/api/v1/ready` (`200`), `ops-health-summary` (`0`), PDF streaming, human sign-off, CSV export, and EICAR malware rejection.

---

## Track 005 — External Cloud Infrastructure & Deferred Feature Scope

1. **Cloud TLS 1.2+ Ingress & Secret Manager Integration:** Deploy behind HTTPS termination with ACM/managed certs, `HSTS`, secret injection (`deploy/env.production.example`), narrow `TRUSTED_PROXIES`, and IAM-role S3 KMS encryption.
2. **Automated PostgreSQL Backups, WAL PITR & Restore Drill:** Configure continuous WAL archiving + encrypted daily snapshots and complete the first documented restore + `reconcile-storage --mode dry-run` drill (`docs/OPERATIONS_AND_BACKUP_RUNBOOK.md`).
3. **Monitoring, Alerting & DB Role Hardening:** Wire readiness/5xx/deletion-outbox/`freshclam` alerts and apply PostgreSQL `SELECT, INSERT`-only privileges for the runtime role on `review_actions` and `audit_events`.
4. **Transactional Email Verification & Password Recovery:** Add `users.email_verified_at` verification emails and out-of-band forgot-password reset token workflows, plus workspace storage quotas and legal counsel approval of `docs/COMMERCIAL_READINESS.md`.
5. **Post-Pilot OCR & Field-Candidate Extraction:** Implement asynchronous OCR/AI candidate extraction linked to document bounding-box evidence while keeping `requireHumanReview = true` strictly enforced.

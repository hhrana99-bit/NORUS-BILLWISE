# NEXT_TASK — Publication Closure, Live Docker E2E & Cloud Provisioning (Track 005)

## Immediate Publication & Verification Actions (Before Staging Pilot)

1. **Publish Remaining Env Template & Task 008 Doc Updates to GitHub `main` (`0b7d501214` -> next commit):**
   - Task 007 code and test changes are already published on `main` at `0b7d5012148d44cf0819ba317de7806853d8dd89` (CI **#46** PASS).
   - Commit and push `deploy/.env.compose.example` (previously skipped by dotfile sync) together with the Task 008 doc updates (`docs/STATUS.md`, `docs/NEXT_TASK.md`, `docs/RELEASE_CHECKLIST.md`) using `git add -f deploy/.env.compose.example` if needed (while keeping real `.env` files and `bun.lock` excluded), then verify `git ls-files deploy/.env.compose.example deploy/env.staging.example deploy/env.production.example` lists all three templates and confirm GitHub Actions passes on the new head SHA.
2. **Execute Live Docker Compose Integration Suite (`deploy/integration/run-compose-e2e.sh`):**
   - Run on a Linux/macOS host with Docker + Compose against live `postgres:16`, `clamd`, and `minio` using synthetic files only:
     - `cp deploy/.env.compose.example .env` (temporary local Compose test only; never commit `.env`)
     - `bash deploy/integration/run-compose-e2e.sh`
   - Capture passing JSON output (`liveIntegrationVerification: "PASS"`) covering `/api/v1/ready` (`200`), invalid upload magic-byte rejection (`415`), CSRF check (`403`), cross-workspace isolation (`404`), human `/verify` (`confirmationNote`), verified edit lock (`409`), CSV export (`export.csv`), `logout` (`401`), `ops-health-summary` (`0`), and live `clamd` EICAR malware rejection.

---

## Track 005 — External Cloud Infrastructure, Legal & Deferred Product Scope (Before Production Go-Live)

1. **Cloud TLS 1.2+ Ingress & Secret Manager Integration:** Deploy behind HTTPS termination (ALB/Cloudflare/managed ingress) with `APP_ENV=staging|production`, `COOKIE_SECURE=true`, `NGINX_HSTS_DIRECTIVE`, real managed secrets (`deploy/env.production.example`), narrow `TRUSTED_PROXIES`, and IAM-role S3 KMS encryption.
2. **Automated PostgreSQL Backups, WAL PITR & Restore Drill:** Configure continuous WAL archiving + encrypted daily snapshots and complete a documented restore + `reconcile-storage --mode dry-run` drill (`docs/OPERATIONS_AND_BACKUP_RUNBOOK.md`).
3. **Monitoring, Alerting & DB Role Hardening:** Configure external alerts for `/api/v1/ready`, `5xx` spikes, `deletion-status` backlog, and `freshclam` DB staleness, and enforce PostgreSQL `SELECT, INSERT`-only runtime privileges on `review_actions` and `audit_events`.
4. **Legal Counsel Sign-Off & Transactional Auth Recovery:** Obtain qualified legal review of `docs/COMMERCIAL_READINESS.md` baselines (ToS, Privacy Policy, DPA, DPDP Act 2023 notices), add transactional email verification (`users.email_verified_at`) + forgot-password reset flows, and add workspace storage quota limits.
5. **Post-Pilot OCR & Field-Candidate Extraction:** Implement asynchronous OCR/AI candidate extraction linked to document bounding-box evidence while keeping `requireHumanReview = true` strictly enforced.
